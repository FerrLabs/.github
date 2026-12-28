import re

from inputs import NotReusable

FIELDS = {"name", "daily", "remotes", "artifacts"}
OUTSIDE_THE_VERDICT = {"if", "concurrency", "needs"}
OUTSIDE_THE_KEY = re.compile(
    r"""
    \bgithub\s*\.\s*(?!(?:com|io|token|workspace|action_path|repository\w*|run_id|run_attempt|server_url|api_url|job
        |event\.repository\.(?:private|name))\b)[\w.*]+
    | \bgithub\s*\[ | \(\s*(?:github|needs)\s*\) | \bneeds\s*[.\[][\w.-]*
    | GITHUB_(?:ACTOR|TRIGGERING_ACTOR|EVENT|BASE_REF|HEAD_REF|REF|SHA)\w*
    | (?:^|[{,])\s*(?:-\s*)?["']?(?:ref|repository|fetch-depth|fetch-tags)["']?\s*:
    | download-artifact | paths-filter | changed-files | \bgit\s+(?:log|fetch)\b
    | (?:^|[{,])\s*(?:-\s*)?["']?(?:image|container)["']?\s*:[ ]*["']?(?!\S*@sha256:[0-9a-f]{64})[^\s"'#]\S*
    | \bimage["']?[ ]*:[ ]*(?:\#.*)?$ | \bcontainer["']?[ ]*:[ ]*(?:\#.*)?\n\s*(?!["']?[\w-]+["']?\s*:\s)\S+
    """,
    re.X | re.I | re.M,
)
SHARED_YAML = re.compile(r"(?:^|[:,\[{-])\s*\*\w[^\s,\[\]{})]*\s*(?=[,\]}#]|$)|(?:^|[{,])\s*[\"']?<<[\"']?\s*:", re.M)
EMPTY_HEADER = re.compile(r"[^:]*:\s*(?:#.*)?")


def sections(text):
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    indent = min((len(line) - len(line.lstrip()) for line in lines), default=0)
    key = re.compile(rf" {{{indent}}}[\"']?([\w-]+)[\"']?\s*:(?:\s|$)")
    found, current = {}, None
    for line in lines:
        match = key.match(line)
        if not match and re.match(rf" {{{indent}}}[^\s-]", line):
            raise NotReusable(f"cannot read the workflow at: {line.strip()}")
        current = match.group(1) if match else current
        found.setdefault(current, []).append(line)
    return {name: "\n".join(block) for name, block in found.items()}


def children(section):
    return sections(section.partition("\n")[2])


def display_name(job_id, fields):
    return re.sub(r"\s+#.*", "", fields.get("name", f"name: {job_id}").partition(":")[2]).strip().strip("\"'")


def require_reusable(workflow, check_id, check):
    unknown = set(check) - FIELDS
    if unknown:
        raise NotReusable(f"unknown fields: {', '.join(sorted(unknown))}")
    if "name" not in check:
        raise NotReusable("its name is missing")
    top = sections(workflow)
    blocks = children(top.get("jobs", ""))
    jobs = {job_id: children(block) for job_id, block in blocks.items()}
    names = {job_id: display_name(job_id, fields) for job_id, fields in jobs.items()}
    variants = (f"{check['name']} (", f"{check['name']} /")
    holders = [job_id for job_id, name in names.items() if name == check["name"] or name.startswith(variants)]
    if holders != [check_id]:
        raise NotReusable(f"the name {check['name']!r} belongs to: {', '.join(holders) or 'no job'}")
    shared = [top.get("env", ""), top.get("defaults", "")]
    block = blocks[check_id]
    if not EMPTY_HEADER.fullmatch(block.partition("\n")[0]) or SHARED_YAML.search("\n".join([*shared, block])):
        raise NotReusable("its definition uses inline or shared YAML")
    verdict = [text for field, text in jobs[check_id].items() if field not in OUTSIDE_THE_VERDICT]
    outside = OUTSIDE_THE_KEY.search("\n".join([*shared, *verdict]))
    if outside:
        raise NotReusable(f"its verdict may depend on more than the tree: {outside.group().strip()}")
