#!/usr/bin/env python3
import argparse
import json
import os
import pathlib
import sys

from new_code import Measures, added_lines
from sonar import Sonar

MIN_NEW_COVERAGE = 80.0
MAX_NEW_DUPLICATION = 3.0
SMALL_CHANGE_LINES = 20


def introduced(current, baseline_keys):
    known = set(baseline_keys)
    return [item for item in current if item["key"] not in known]


def failures(issues, measures, check_coverage):
    result = []
    if issues:
        result.append(f"{len(issues)} new issue(s), 0 allowed")
    if measures.new_lines < SMALL_CHANGE_LINES:
        return result
    if check_coverage and measures.coverage is not None and measures.coverage < MIN_NEW_COVERAGE:
        result.append(f"coverage on new code {measures.coverage:.1f}%, {MIN_NEW_COVERAGE:.0f}% required")
    if measures.duplication > MAX_NEW_DUPLICATION:
        result.append(f"duplication on new code {measures.duplication:.1f}%, {MAX_NEW_DUPLICATION:.0f}% allowed")
    return result


def repo_path(directory, component):
    path = component.split(":", 1)[-1]
    return os.path.normpath(os.path.join(directory, path))


def escape(value, in_property=False):
    value = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return value.replace(":", "%3A").replace(",", "%2C") if in_property else value


def annotate(level, directory, item, rule):
    path = escape(repo_path(directory, item["component"]), in_property=True)
    location = f"file={path}" + (f",line={item['line']}" if "line" in item else "")
    print(f"::{level} {location},title={escape(rule, in_property=True)}::{escape(item['message'])}")


def summary(directory, issues, hotspots, measures, problems):
    lines = [f"## SonarQube PR gate: {'failed' if problems else 'passed'}", ""]
    lines += [f"- {problem}" for problem in problems]
    coverage = "n/a" if measures.coverage is None else f"{measures.coverage:.1f}%"
    lines += ["", f"New lines: {measures.new_lines}, coverage: {coverage}, duplication: {measures.duplication:.1f}%"]
    if issues:
        lines += ["", "| Rule | Location | Message |", "|---|---|---|"]
        for issue in issues:
            location = f"{repo_path(directory, issue['component'])}:{issue.get('line', '')}"
            message = issue["message"].replace("|", "\\|")
            lines.append(f"| `{issue['rule']}` | `{location}` | {message} |")
    if hotspots:
        lines += ["", f"{len(hotspots)} new security hotspot(s) to review after merge (not blocking)."]
    if measures.uncovered and any("coverage" in problem for problem in problems):
        lines += ["", "Uncovered new lines:", ""]
        for path, numbers in sorted(measures.uncovered.items()):
            lines.append(f"- `{os.path.normpath(os.path.join(directory, path))}`: {', '.join(map(str, numbers))}")
    return "\n".join(lines) + "\n"


def measure(sonar, directory):
    measures = Measures()
    for path, added in added_lines(directory).items():
        sources = sonar.source_lines(path)
        if sources is None or sonar.is_test_file(path):
            continue
        measures.add(path, sources, added)
    return measures


def wait_for_report(sonar, directory):
    report = pathlib.Path(directory, ".scannerwork", "report-task.txt")
    entries = (line.partition("=") for line in report.read_text().splitlines())
    properties = {name: value for name, _, value in entries}
    sonar.wait_for_task(properties["ceTaskId"])
    report.unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["token", "snapshot", "verdict"])
    parser.add_argument("--directory", default=".")
    parser.add_argument("--baseline", type=pathlib.Path)
    parser.add_argument("--coverage", action="store_true")
    arguments = parser.parse_args()
    url = os.environ["SONAR_URL"]

    if arguments.command == "token":
        admin = Sonar(url, "admin", "admin")
        admin.wait_until_up()
        print(admin.create_token())
        return 0

    sonar = Sonar(url, os.environ["SONAR_TOKEN"])
    wait_for_report(sonar, arguments.directory)

    if arguments.command == "snapshot":
        keys = {"issues": [i["key"] for i in sonar.issues()], "hotspots": [h["key"] for h in sonar.hotspots()]}
        arguments.baseline.write_text(json.dumps(keys))
        return 0

    baseline = {"issues": [], "hotspots": []}
    if arguments.baseline.exists():
        baseline = json.loads(arguments.baseline.read_text())
    issues = introduced(sonar.issues(), baseline["issues"])
    hotspots = introduced(sonar.hotspots(), baseline["hotspots"])
    measures = measure(sonar, arguments.directory)
    problems = failures(issues, measures, arguments.coverage)

    for issue in issues:
        annotate("error", arguments.directory, issue, issue["rule"])
    for hotspot in hotspots:
        annotate("warning", arguments.directory, hotspot, hotspot["ruleKey"])
    report = summary(arguments.directory, issues, hotspots, measures, problems)
    print(report)
    if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(step_summary, "a", encoding="utf-8") as handle:
            handle.write(report)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
