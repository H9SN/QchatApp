
import os
import subprocess
import sys

PROJECT = "/storage/emulated/0/Fox/QchatApp"

def run(cmd):
    print("\\n>", " ".join(cmd))
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "1"
    env["GIT_ASKPASS"] = ""
    subprocess.run(cmd, cwd=PROJECT, check=True, env=env)


def main():
    os.chdir(PROJECT)

    username = input("GitHub username: ").strip()
    repo = input("Repository name [QchatApp]: ").strip() or "QchatApp"

    if not username:
        print("Username is required.")
        return

    remote = f"https://github.com/{username}/{repo}.git"

    try:
        # Git ownership fix
        run([
            "git", "config", "--global",
            "--add", "safe.directory", PROJECT
        ])

        # Initialize repository if needed
        if not os.path.isdir(".git"):
            run(["git", "init"])

        run(["git", "branch", "-M", "main"])

        # Configure identity if missing
        name = subprocess.run(
            ["git", "config", "user.name"],
            capture_output=True, text=True
        ).stdout.strip()

        email = subprocess.run(
            ["git", "config", "user.email"],
            capture_output=True, text=True
        ).stdout.strip()

        if not name:
            run(["git", "config", "user.name", username])

        if not email:
            email = input("Git email: ").strip()
            run(["git", "config", "user.email", email])

        # Add project files
        run(["git", "add", "."])

        # Commit only if changes exist
        result = subprocess.run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=PROJECT
        )

        if result.returncode != 0:
            run(["git", "commit", "-m", "QchatApp build"])
        else:
            print("No new changes to commit.")

        # Configure remote
        remotes = subprocess.run(
            ["git", "remote"],
            capture_output=True, text=True
        ).stdout.split()

        if "origin" in remotes:
            run(["git", "remote", "set-url", "origin", remote])
        else:
            run(["git", "remote", "add", "origin", remote])

        # Upload
        subprocess.run(
            ["git", "-c", "credential.helper=", "push", "-u", "origin", "main"],
            cwd=PROJECT,
            check=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "1", "GIT_ASKPASS": ""}
        )

        print("\nSUCCESS: Project uploaded to GitHub.")
        print(f"https://github.com/{username}/{repo}")

    except subprocess.CalledProcessError:
        print("\nUPLOAD FAILED.")
        print("Check repository name, GitHub access and login.")

if __name__ == "__main__":
    main()

