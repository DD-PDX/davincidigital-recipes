#!/usr/local/autopkg/python
"""Stage the Axios Client Sandbox kit from a local git clone into a pkg root.

The kit repo is private, so the AutoPkg host packages a clone of it instead of downloading a release.
Set SOURCE_DIR in the recipe override to the clone's path. Before staging, the clone is updated with
`git pull --ff-only` (needs the host's git credentials for the private repo); if that fails, the run
warns and packages what is checked out. The pkg installs the kit system-wide:

    /Library/Axios/ClientSandbox/            client-sandbox, image/, README.md, VERSION
    /usr/local/bin/client-sandbox            symlink to the launcher

Per-user state (Out folders, clients.txt, config, the container image) stays in each user's
~/ClientSandbox and is created on first run.

Version: YYYY.MM.DD.<commit count> from HEAD, so it only ever goes up on one branch. A clone with
uncommitted changes is refused unless allow_dirty is set, so a pkg always matches a commit.
"""

import os
import shutil
import subprocess

from autopkglib import Processor, ProcessorError

__all__ = ["AxiosClientSandboxKitStager"]

# What goes into the pkg, relative to the clone. Everything else (CI, tests, HANDOFF, autopkg/) stays out.
KIT_FILES = ["client-sandbox", "README.md"]
KIT_DIRS = ["image"]
INSTALL_DIR = "Library/Axios/ClientSandbox"
LINK_PATH = "usr/local/bin/client-sandbox"


class AxiosClientSandboxKitStager(Processor):
    description = __doc__
    input_variables = {
        "source_dir": {
            "required": True,
            "description": "Path to the AxiosClientSandboxKit git clone on this host.",
        },
        "git_pull": {
            "required": False,
            "default": True,
            "description": "Run git pull --ff-only in the clone first.",
        },
        "pkgroot": {
            "required": True,
            "description": "Pkg root to create. Emptied first.",
        },
        "allow_dirty": {
            "required": False,
            "default": False,
            "description": "Package a clone with uncommitted changes (testing only).",
        },
    }
    output_variables = {
        "version": {"description": "Kit version, YYYY.MM.DD.<commit count>."},
        "kit_commit": {"description": "Short commit hash the pkg was built from."},
    }

    def git(self, source_dir, *args):
        try:
            # Never prompt for credentials: AutoPkgr runs unattended and a prompt would hang the run.
            return subprocess.run(
                ["/usr/bin/git", "-C", source_dir, *args],
                check=True, capture_output=True, text=True, timeout=120,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            ).stdout.strip()
        except subprocess.CalledProcessError as err:
            raise ProcessorError(f"git {' '.join(args)} failed in {source_dir}: {err.stderr.strip()}")
        except subprocess.TimeoutExpired:
            raise ProcessorError(f"git {' '.join(args)} timed out in {source_dir}")

    @staticmethod
    def flag(value):
        return str(value).strip().lower() in ("1", "true", "yes")

    def main(self):
        raw_source = str(self.env.get("source_dir") or "").strip()
        if not raw_source or "%" in raw_source:
            raise ProcessorError(
                "SOURCE_DIR is not set. Make an override and set SOURCE_DIR to the path of the "
                "AxiosClientSandboxKit clone on this host."
            )
        source_dir = os.path.realpath(os.path.expanduser(raw_source))
        pkgroot = self.env["pkgroot"]
        allow_dirty = self.flag(self.env.get("allow_dirty", False))

        if not os.path.isfile(os.path.join(source_dir, "client-sandbox")):
            raise ProcessorError(f"{source_dir} is not an AxiosClientSandboxKit clone (no client-sandbox).")

        if self.flag(self.env.get("git_pull", True)):
            # A stale clone only means an older version, which MunkiImporter then skips, so warn
            # rather than fail when the network or credentials aren't there.
            try:
                self.output(self.git(source_dir, "pull", "--ff-only") or "git pull: nothing new")
            except ProcessorError as err:
                self.output(f"WARNING: {err}; packaging the commit that is checked out.")

        # Only tracked kit files count; untracked scratch files elsewhere in the clone don't matter.
        dirty = self.git(source_dir, "status", "--porcelain", "--untracked-files=no", "--", *KIT_FILES, *KIT_DIRS)
        if dirty and not allow_dirty:
            raise ProcessorError(
                f"Uncommitted changes in the kit at {source_dir}:\n{dirty}\nCommit or discard them, then run again."
            )

        date = self.git(source_dir, "log", "-1", "--format=%cd", "--date=format:%Y.%m.%d")
        count = self.git(source_dir, "rev-list", "--count", "HEAD")
        commit = self.git(source_dir, "rev-parse", "--short", "HEAD")
        version = f"{date}.{count}"
        if dirty:
            self.output(f"WARNING: packaging uncommitted changes (allow_dirty) as {version}")

        if os.path.exists(pkgroot):
            shutil.rmtree(pkgroot)
        kit = os.path.join(pkgroot, INSTALL_DIR)
        os.makedirs(kit)
        for name in KIT_DIRS:
            shutil.copytree(os.path.join(source_dir, name), os.path.join(kit, name))
        for name in KIT_FILES:
            shutil.copy2(os.path.join(source_dir, name), os.path.join(kit, name))

        # Same stamp scripts/package.sh applies, so `client-sandbox version` reports the pkg version.
        launcher = os.path.join(kit, "client-sandbox")
        with open(launcher, encoding="utf-8") as f:
            text = f.read()
        if 'VERSION="dev"' not in text:
            raise ProcessorError('client-sandbox no longer contains VERSION="dev"; update the stager.')
        with open(launcher, "w", encoding="utf-8") as f:
            f.write(text.replace('VERSION="dev"', f'VERSION="{version}"', 1))
        with open(os.path.join(kit, "VERSION"), "w", encoding="utf-8") as f:
            f.write(f"{version} ({commit})\n")

        # World-readable kit, executable launcher. PkgCreator sets root:wheel ownership.
        for dirpath, dirnames, filenames in os.walk(pkgroot):
            for d in dirnames:
                os.chmod(os.path.join(dirpath, d), 0o755)
            for fn in filenames:
                os.chmod(os.path.join(dirpath, fn), 0o644)
        os.chmod(launcher, 0o755)

        link = os.path.join(pkgroot, LINK_PATH)
        os.makedirs(os.path.dirname(link))
        os.symlink("/" + INSTALL_DIR + "/client-sandbox", link)

        self.env["version"] = version
        self.env["kit_commit"] = commit
        self.output(f"Staged kit {version} ({commit}) from {source_dir}")


if __name__ == "__main__":
    PROCESSOR = AxiosClientSandboxKitStager()
    PROCESSOR.execute_shell()
