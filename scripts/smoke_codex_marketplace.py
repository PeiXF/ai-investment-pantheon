"""Exercise Codex Marketplace installation and upgrade with an isolated profile and local fixtures."""

import argparse
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from build_codex_marketplace import MARKETPLACE, METHODS, NAME, ROOT

MANIFESTS = (Path("plugin.json"), Path(".codex-plugin/plugin.json"), Path(".claude-plugin/plugin.json"))
SELECTOR = f"{NAME}@{NAME}"
SKILLS = {NAME, *METHODS}
TIMEOUT = 30


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def skills_list(codex, work, env):
    responses = queue.Queue()

    def read_responses(stdout):
        try:
            for line in stdout:
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("expected a JSON-RPC object")
                if message.get("id") in (1, 2):
                    responses.put(message)
        except ValueError as error:
            responses.put(error)
        finally:
            responses.put(None)

    with subprocess.Popen([codex, "app-server", "--listen", "stdio://"], cwd=work, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8") as server:
        def send(*requests):
            server.stdin.write("".join(json.dumps(request) + "\n" for request in requests))
            server.stdin.flush()

        def receive(request_id):
            response = responses.get(timeout=TIMEOUT)
            require(response is not None, "Codex app-server closed before returning the skills list.")
            require(not isinstance(response, ValueError), f"Invalid Codex app-server message: {response}")
            require(response["id"] == request_id and "result" in response,
                    f"Unexpected Codex app-server response: {response}")
            return response["result"]

        reader = threading.Thread(target=read_responses, args=(server.stdout,), daemon=True)
        reader.start()
        try:
            send({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": f"{NAME}-marketplace-smoke", "version": "1.0.0"},
            }})
            require(Path(receive(1)["codexHome"]).resolve() == Path(env["CODEX_HOME"]),
                    "Codex home was not isolated.")
            send({"method": "initialized"}, {"id": 2, "method": "skills/list", "params": {
                "cwds": [str(work)], "forceReload": True,
            }})
            [entry] = receive(2)["data"]
        except queue.Empty as error:
            raise SystemExit("Timed out waiting for the Codex app-server skills list.") from error
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
            reader.join()

    require(Path(entry["cwd"]).resolve() == work, "Codex skills were listed for the wrong directory.")
    require(not entry["errors"], f"Codex skill discovery errors: {entry['errors']}")
    return [skill for skill in entry["skills"] if skill.get("pluginId") == SELECTOR]


def verify_skills(codex, work, env, installed):
    skills = skills_list(codex, work, env)
    expected = {f"{NAME}:{name}": installed / "skills" / name / "SKILL.md" for name in SKILLS}
    paths = {skill["name"]: Path(skill["path"]).resolve() for skill in skills if skill["enabled"]}
    require(len(skills) == len(expected) and paths == expected,
            f"Unexpected skills from {SELECTOR}: {paths}")
    require(all(path.is_file() for path in paths.values()), "A discovered skill does not exist on disk.")


def smoke(codex, base):
    home = base / "home"
    codex_home = base / "codex"
    work = base / "work outside the checkout"
    for directory in (home, codex_home, work):
        directory.mkdir()
    (codex_home / "config.toml").write_text('cli_auth_credentials_store = "file"\n', encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home), "USERPROFILE": str(home), "CODEX_HOME": str(codex_home),
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "file",
    }

    def run(*command, input_text=None):
        result = subprocess.run(command, cwd=work, env=env, input=input_text, check=False,
                                capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT)
        require(result.returncode == 0, f"{command} failed:\n{result.stderr}\n{result.stdout}")
        return result.stdout

    def plugin(*args):
        return json.loads(run(codex, "plugin", *args, "--json"))

    def install(version):
        result = plugin("add", SELECTOR)
        require((result["pluginId"], result["version"]) == (SELECTOR, version),
                f"Unexpected Codex installation result: {result}")
        installed = Path(result["installedPath"]).resolve()
        require(installed.is_relative_to(codex_home), f"Codex installed outside its isolated home: {installed}")
        verify_skills(codex, work, env, installed)
        return installed

    def uninstall():
        require(plugin("remove", SELECTOR)["pluginId"] == SELECTOR, "Codex removed the wrong plugin.")
        require(not skills_list(codex, work, env), "Codex still discovers the uninstalled plugin.")
        require(plugin("marketplace", "remove", NAME)["marketplaceName"] == NAME,
                "Codex removed the wrong marketplace.")
        require(all(item["name"] != NAME for item in plugin("marketplace", "list")["marketplaces"]),
                "Codex still lists the removed marketplace.")

    def verify_runtime(installed):
        fixture = work / "dcf.json"
        shutil.copy2(ROOT / "tests/fixtures/dcf-single.json", fixture)
        python = (sys.executable, "-I", "-B")
        agent = installed / "skills" / NAME
        launcher = (*python, str(agent / "scripts/pantheon_cli.py"))
        methods = json.loads(run(*launcher, "doctor"))["skills"]
        runtime = agent / "runtime/pantheon/skill_resources"
        paths = {name: Path(method["path"]) for name, method in methods.items()}
        require(paths == {name: runtime / source for name, source in METHODS.items()},
                f"Unexpected installed Agent methods: {paths}")
        storage = json.loads(run(*launcher, "storage"))
        require(Path(storage["data_dir"]) == home / ".pantheon", "Agent storage was not isolated.")

        script = Path("scripts/calculate_dcf.py")
        calculator = installed / "skills/intrinsic-valuation" / script
        agent_value = json.loads(run(*launcher, "value", str(fixture)))
        skill_value = json.loads(run(*python, str(calculator), input_text=fixture.read_text(encoding="utf-8")))
        require(agent_value["result"] == skill_value and skill_value["value_per_share"] == "30.000000"
                and skill_value["discount_to_scenario_value"] == "0.333333",
                f"Unexpected installed DCF values: Agent={agent_value['result']}, skill={skill_value}")
        require(agent_value["calculator_sha256"] == methods["intrinsic-valuation"]["dcf_sha256"]
                == hashlib.sha256((runtime / METHODS["intrinsic-valuation"] / script).read_bytes()).hexdigest()
                == hashlib.sha256(calculator.read_bytes()).hexdigest(), "The installed DCF calculators differ.")

    print(run(codex, "--version").strip())
    index = json.loads((ROOT / MARKETPLACE).read_text(encoding="utf-8"))
    [entry] = index["plugins"]
    plugin_path = Path(entry["source"]["path"])
    source = base / "marketplace fixture"
    (source / MARKETPLACE.parent).mkdir(parents=True)
    shutil.copy2(ROOT / MARKETPLACE, source / MARKETPLACE)
    shutil.copytree(ROOT / plugin_path, source / plugin_path)
    manifests = {
        source / plugin_path / path: json.loads((ROOT / plugin_path / path).read_text(encoding="utf-8"))
        for path in MANIFESTS
    }
    [version] = {manifest["version"] for manifest in manifests.values()}
    major, minor, patch = map(int, version.split("."))
    updated = f"{major}.{minor}.{patch + 1}"

    def change_fixture_version():
        for path, manifest in manifests.items():
            path.write_text(json.dumps({**manifest, "version": updated}), encoding="utf-8")

    result = plugin("marketplace", "add", str(source))
    require(result["marketplaceName"] == NAME and Path(result["installedRoot"]).resolve() == source,
            f"Unexpected local marketplace registration: {result}")
    verify_runtime(install(version))
    change_fixture_version()
    verify_runtime(install(updated))
    uninstall()
    print(f"Local marketplace: {version} → synthetic {updated}, five discoverable skills, installed DCF 30.000000, removal")

    for path in manifests:
        shutil.copy2(ROOT / path.relative_to(source), path)
    git = ("git", "-C", str(source))

    def commit(message):
        run(*git, "add", "--all")
        run(*git, "-c", "user.name=Marketplace Smoke", "-c", "user.email=smoke@example.invalid",
            "commit", "-qm", message)

    run(*git, "init", "-b", "main")
    commit("Initial marketplace fixture")
    url = "https://pantheon-marketplace.invalid/fixture.git"
    # Exercise Codex's Git transport while allowing Git to access only the temporary local repository.
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.file://{source}.insteadOf", GIT_CONFIG_VALUE_0=url)
    require(plugin("marketplace", "add", url, "--ref", "main")["marketplaceName"] == NAME,
            "Codex registered the wrong Git marketplace.")
    installed = install(version)
    change_fixture_version()
    commit("Updated marketplace fixture")
    result = plugin("marketplace", "upgrade", NAME)
    require(not result["errors"] and result["selectedMarketplaces"] == [NAME] and result["upgradedRoots"],
            f"Unexpected Git marketplace upgrade: {result}")
    verify_skills(codex, work, env, installed.with_name(updated))
    verify_runtime(installed.with_name(updated))
    uninstall()
    print(f"Temporary Git marketplace: {version} → synthetic {updated}, five discoverable skills, installed DCF, removal")
    print("Codex skill discovery verified offline. No sign-in or model turn was used.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", default="codex", help="Codex CLI executable (default: codex)")
    args = parser.parse_args()
    codex = shutil.which(args.codex)
    require(codex is not None, f"Codex CLI executable not found: {args.codex}")
    with tempfile.TemporaryDirectory(prefix="pantheon-marketplace-") as directory:
        smoke(str(Path(codex).resolve()), Path(directory).resolve())


if __name__ == "__main__":
    main()
