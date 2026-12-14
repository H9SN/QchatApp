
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
