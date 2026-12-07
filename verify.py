"""Harbor verifier: run the upstream suite and generated feature tests separately."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET


def run_suite(name, arguments, output):
    xml = output / f"{name}.xml"
    command = [
        sys.executable, "-m", "pytest", "-q", "--tb=short",
        "-o", "junit_family=legacy", f"--junitxml={xml}", *arguments,
    ]
    with (output / f"{name}.log").open("w") as log:
        process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=240)
    cases = []
    if xml.exists():
        for case in ET.parse(xml).iter("testcase"):
            status = next(
                (tag for tag in ("error", "failure", "skipped") if case.find(tag) is not None),
                "passed",
            )
            filename = case.get("file", "")
            module = filename.removesuffix(".py").replace("/", ".")
            classname = case.get("classname", "")
            nested = classname.removeprefix(module).strip(".").replace(".", "::")
            nodeid = "::".join(part for part in (filename, nested, case.get("name", "")) if part)
            cases.append({"nodeid": nodeid, "status": status})
    return {"exit_code": process.returncode, "cases": cases}


def main():
    os.chdir("/app")
    profile_path = Path("/tests/repository.json")
    profile = json.loads(profile_path.read_text()) if profile_path.exists() else {"test_path": "tests"}
    output = Path("/logs/verifier")
    output.mkdir(parents=True, exist_ok=True)
    interfaces = sorted(path.name for path in Path("/sys/class/net").iterdir())
    (output / "isolation.json").write_text(json.dumps({"network_interfaces": interfaces}) + "\n")
    if interfaces != ["lo"]:
        raise RuntimeError("Task container must have only the loopback network interface.")
    feature = Path(profile["test_path"]) / "test_factory_feature.py"
    regression = run_suite("regression", [profile["test_path"], f"--ignore={feature}"], output)
    shutil.copyfile("/tests/test_feature.py", feature)
    features = run_suite("feature", [str(feature)], output)
    regression_ok = (
        regression["exit_code"] == 0
        and any(case["status"] == "passed" for case in regression["cases"])
        and all(case["status"] in ("passed", "skipped") for case in regression["cases"])
    )
    feature_cases = features["cases"]
    valid_features = (
        features["exit_code"] in (0, 1)
        and bool(feature_cases)
        and all(case["status"] in ("passed", "failure") for case in feature_cases)
    )
    reward = 0.0
    if regression_ok and valid_features:
        reward = sum(case["status"] == "passed" for case in feature_cases) / len(feature_cases)
    report = {
        "regression": regression,
        "feature": features,
        "regression_ok": regression_ok,
        "valid_features": valid_features,
        "reward": reward,
    }
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    (output / "reward.txt").write_text(str(reward) + "\n")
    print(json.dumps({key: report[key] for key in ("regression_ok", "valid_features", "reward")}))


if __name__ == "__main__":
    main()
