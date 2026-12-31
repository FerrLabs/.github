import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request

PROJECT = "pr-gate"
PAGE_SIZE = 500


class Sonar:
    def __init__(self, url, user, password=""):
        self.url = url.rstrip("/")
        credentials = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {credentials}"}

    def call(self, path, data=None, **params):
        url = f"{self.url}/{path}?{urllib.parse.urlencode(params)}"
        body = urllib.parse.urlencode(data).encode() if data else None
        request = urllib.request.Request(url, data=body, headers=self.headers)
        # nosemgrep: dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    def wait_until_up(self, attempts=120, delay=5):
        for _ in range(attempts):
            try:
                if self.call("api/system/status")["status"] == "UP":
                    return
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(delay)
        raise SystemExit("::error::the throwaway SonarQube did not start")

    def create_token(self):
        return self.call("api/user_tokens/generate", data={"name": PROJECT})["token"]

    def wait_for_task(self, task_id, attempts=360, delay=2):
        for _ in range(attempts):
            status = self.call("api/ce/task", id=task_id)["task"]["status"]
            if status == "SUCCESS":
                return
            if status in ("FAILED", "CANCELED"):
                raise SystemExit(f"::error::SonarQube analysis task {status}")
            time.sleep(delay)
        raise SystemExit("::error::SonarQube did not process the analysis in time")

    def paginate(self, path, key, **params):
        page = 1
        while True:
            response = self.call(path, ps=PAGE_SIZE, p=page, **params)
            yield from response[key]
            if page * PAGE_SIZE >= response["paging"]["total"]:
                return
            page += 1

    def issues(self):
        return list(self.paginate("api/issues/search", "issues", components=PROJECT, resolved="false"))

    def hotspots(self):
        return list(self.paginate("api/hotspots/search", "hotspots", project=PROJECT))

    def is_test_file(self, path):
        component = self.call("api/components/show", component=f"{PROJECT}:{path}")
        return component["component"]["qualifier"] == "UTS"

    def source_lines(self, path):
        try:
            return self.call("api/sources/lines", key=f"{PROJECT}:{path}")["sources"]
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise
