
import json
import subprocess
from pathlib import Path

ROOT = Path("/storage/emulated/0/Fox/QchatApp")

APP = ROOT / "app.py"
HTML = ROOT / "index.html"

if not APP.exists() or not HTML.exists():
    raise SystemExit("ERROR: app.py or index.html is missing!")

ROOT.mkdir(parents=True, exist_ok=True)

# --------------------------------------------------
# Electron desktop window
# --------------------------------------------------

main_js = r"""
const { app, BrowserWindow, session } = require('electron');
const { spawn } = require('child_process');
const path = require('path');
const http = require('http');

let server;
let win;

const URL = 'http://127.0.0.1:5001/';

function checkServer() {
    return new Promise(resolve => {
        const req = http.get(URL, res => {
            res.resume();
            resolve(res.statusCode === 200);
        });

        req.on('error', () => resolve(false));
        req.setTimeout(1000, () => {
            req.destroy();
            resolve(false);
        });
    });
}

async function waitServer() {
    for (let i = 0; i < 90; i++) {
        if (await checkServer()) return true;
        await new Promise(r => setTimeout(r, 1000));
    }
    return false;
}

async function createWindow() {
    session.defaultSession.setPermissionRequestHandler(
        (webContents, permission, callback, details) => {
            const allowedOrigin =
                details.requestingUrl &&
                details.requestingUrl.startsWith(URL);

            callback(
                allowedOrigin &&
                ['media', 'notifications'].includes(permission)
            );
        }
    );

    session.defaultSession.setPermissionCheckHandler(
        (webContents, permission, origin) => {
            return origin.startsWith(URL) &&
                ['media', 'notifications'].includes(permission);
        }
    );

    const exe = path.join(
        process.resourcesPath,
        'server',
        'QchatServer.exe'
    );

    server = spawn(exe, [], {
        windowsHide: true,
        stdio: 'ignore'
    });

    const ready = await waitServer();

    if (!ready) {
        app.quit();
        return;
    }

    win = new BrowserWindow({
        width: 1150,
        height: 750,
        minWidth: 750,
        minHeight: 550,
        title: 'Qchat Network',
        autoHideMenuBar: true,
        webPreferences: {
            nodeIntegration: false,
            contextIsolation: true,
            sandbox: true
        }
    });

    win.loadURL(URL);

    win.on('closed', () => {
        win = null;
    });
}

app.whenReady().then(createWindow);

app.on('window-all-closed', () => {
    if (server) server.kill();
    app.quit();
});

app.on('before-quit', () => {
    if (server) server.kill();
});
"""

(ROOT / "main.js").write_text(main_js, encoding="utf-8")

# --------------------------------------------------
# Python server launcher
# --------------------------------------------------

server_py = r"""
import os
import sys
import app

DATA = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "QchatNetwork"
)

os.makedirs(DATA, exist_ok=True)

app.BASE = getattr(sys, "_MEIPASS", os.path.dirname(__file__))
app.DB = os.path.join(DATA, "qchat.db")
app.UP = os.path.join(DATA, "uploads")
app.CRT = os.path.join(DATA, "qchat.crt")
app.KEY = os.path.join(DATA, "qchat.key")

os.makedirs(app.UP, exist_ok=True)

app.main()
"""

(ROOT / "server_launcher.py").write_text(
    server_py, encoding="utf-8"
)

# --------------------------------------------------
# Electron package
# --------------------------------------------------

package = {
    "name": "qchat-network",
    "version": "1.0.0",
    "description": "Qchat Network Desktop",
    "main": "main.js",
    "scripts": {
        "dist": "electron-builder --win nsis --x64"
    },
    "devDependencies": {
        "electron": "22.3.27",
        "electron-builder": "24.13.3"
    },
    "build": {
        "appId": "com.fox.qchat",
        "productName": "Qchat",
        "directories": {
            "output": "release"
        },
        "files": [
            "main.js",
            "package.json"
        ],
        "extraResources": [
            {
                "from": "resources/server",
                "to": "server"
            }
        ],
        "win": {
            "target": [
                {
                    "target": "nsis",
                    "arch": ["x64"]
                }
            ]
        },
        "nsis": {
            "oneClick": False,
            "perMachine": False,
            "allowToChangeInstallationDirectory": True
        }
    }
}

(ROOT / "package.json").write_text(
    json.dumps(package, indent=2),
    encoding="utf-8"
)

# --------------------------------------------------
# GitHub Actions Windows 7 x64 build
# --------------------------------------------------

workflow = r"""
name: Qchat Windows 7 x64

on:
  push:
    branches:
      - "**"
  workflow_dispatch:

permissions:
  contents: read

jobs:
  build:
    runs-on: windows-2022

    steps:
      - name: Checkout
        uses: actions/checkout@v4

      - name: Setup Python x64
        uses: actions/setup-python@v5
        with:
          python-version: "3.8.10"
          architecture: x64

      - name: Build Python server
        shell: pwsh
        run: |
          python -m pip install --upgrade pip
          python -m pip install pyinstaller==5.13.2
          New-Item -ItemType Directory -Force resources/server
          pyinstaller --noconfirm --clean --onefile --noconsole `
            --name QchatServer `
            --hidden-import app `
            --add-data "index.html;." `
            --add-data "logo.svg;." `
            server_launcher.py
          Copy-Item dist/QchatServer.exe resources/server/

      - name: Setup Node
        uses: actions/setup-node@v4
        with:
          node-version: "16.20.2"

      - name: Install Electron
        run: npm install --no-audit --no-fund

      - name: Build Qchat EXE
        run: npm run dist

      - name: Upload installer
        uses: actions/upload-artifact@v4
        with:
          name: Qchat-Windows7-64bit
          path: release/*.exe
          if-no-files-found: error
          retention-days: 14
"""

workflow_dir = ROOT / ".github" / "workflows"
workflow_dir.mkdir(parents=True, exist_ok=True)

(workflow_dir / "build.yml").write_text(
    workflow.strip() + "\n",
    encoding="utf-8"
)

# --------------------------------------------------
# Git upload
# --------------------------------------------------

print("\nQchat build files created.")

try:
    subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.DEVNULL
    )

    answer = input("Upload project to GitHub now? (y/n): ").strip().lower()

    if answer == "y":
        subprocess.run(["git", "add", "."], cwd=ROOT, check=True)

        subprocess.run(
            ["git", "commit", "-m", "Build Qchat Windows 7 desktop app"],
            cwd=ROOT,
            check=True
        )

        subprocess.run(["git", "push"], cwd=ROOT, check=True)

        print("\nUploaded. Open GitHub Actions to get Qchat.exe.")

except subprocess.CalledProcessError:
    print("\nGit upload failed.")
    print("Make sure this folder is a GitHub repository.")

print("\nProject:", ROOT)
print("Workflow:", workflow_dir / "build.yml")
