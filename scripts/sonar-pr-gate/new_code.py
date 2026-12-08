import re
import subprocess
from dataclasses import dataclass, field

HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")


def target_path(header):
    target = header[4:].split("\t")[0]
    return None if target == "/dev/null" else target


def hunk_range(hunk):
    start = int(hunk[1])
    count = 1 if hunk[2] is None else int(hunk[2])
    return range(start, start + count)


def parse_added_lines(diff):
    added = {}
    path = None
    in_header = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, in_header = None, True
        elif in_header and line.startswith("+++ "):
            path = target_path(line)
        elif hunk := HUNK.match(line):
            in_header = False
            if path and (numbers := hunk_range(hunk)):
                added.setdefault(path, set()).update(numbers)
    return added


def added_lines(directory, base="HEAD^1", head="HEAD"):
    diff = subprocess.run(
        ["git", "-C", directory, "-c", "core.quotepath=off", "diff", "--relative", "--no-color",
         "--no-ext-diff", "--no-prefix", "--unified=0", "--find-renames", base, head],
        check=True, capture_output=True, text=True, errors="replace",
    ).stdout
    return parse_added_lines(diff)


@dataclass
class Measures:
    new_lines: int = 0
    duplicated: int = 0
    to_cover: int = 0
    covered: int = 0
    uncovered: dict = field(default_factory=dict)

    def add(self, path, sources, added):
        for source in sources:
            number = source["line"]
            if number not in added:
                continue
            self.new_lines += 1
            self.duplicated += bool(source.get("duplicated"))
            hits = source.get("lineHits")
            conditions = source.get("conditions", 0)
            covered_conditions = source.get("coveredConditions", 0)
            if hits is not None:
                self.to_cover += 1
                self.covered += hits > 0
            self.to_cover += conditions
            self.covered += covered_conditions
            if hits == 0 or covered_conditions < conditions:
                self.uncovered.setdefault(path, []).append(number)

    @property
    def coverage(self):
        return 100 * self.covered / self.to_cover if self.to_cover else None

    @property
    def duplication(self):
        return 100 * self.duplicated / self.new_lines if self.new_lines else 0.0
