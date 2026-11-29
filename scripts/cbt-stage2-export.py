"""Private Firestore archive for Stage 2. Run in an authenticated Google Cloud Shell."""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

PROJECT = "cbt-app-63991"
ROOT = f"projects/{PROJECT}/databases/(default)/documents"
API = "https://firestore.googleapis.com/v1/"
ROOT_COLLECTIONS = set("""
    auditLogs examAssignments examPapers examPins examResults examSessionProofs
    examSessions exams questions requestLimits school studentExamCodeHashes users
""".split())


def export_snapshot(call):
    # Obtain the server's snapshot time even if this probe document is missing.
    probe = call(ROOT + ":batchGet", {"documents": [ROOT + "/school/settings"],
                                     "mask": {"fieldPaths": ["migrationReadTimeProbe"]}})
    read_time = probe[0]["readTime"]
    paths = {}
    documents = {}

    def pages(resource, params, post):
        params = {**params, "pageSize": 300, "readTime": read_time}
        while True:
            if post:
                page = call(resource, params)
            else:
                page = call(resource + "?" + urlencode(params), None)
            yield page
            token = page.get("nextPageToken")
            if not token:
                return
            if token == params.get("pageToken"):
                raise ValueError("Pagination stalled")
            params["pageToken"] = token

    def walk(parent=""):
        resource = ROOT + ("/" + quote(parent, safe="/") if parent else "")
        names = set() if parent else ROOT_COLLECTIONS.copy()
        for page in pages(resource + ":listCollectionIds", {}, True):
            names.update(page.get("collectionIds", []))
        for name in sorted(names):
            path = f"{parent}/{name}" if parent else name
            paths[path] = 0
            for page in pages(ROOT + "/" + quote(path, safe="/"), {"showMissing": "true"}, False):
                for doc in page.get("documents", []):
                    prefix = ROOT + "/" + path + "/"
                    if not doc["name"].startswith(prefix):
                        raise ValueError("Unexpected source path")
                    doc_id = doc["name"][len(prefix):]
                    if not doc_id or "/" in doc_id:
                        raise ValueError("Unexpected source document ID")
                    child = path + "/" + doc_id
                    if "createTime" in doc:
                        if child in documents:
                            raise ValueError("Repeated source document")
                        documents[child] = doc
                        paths[path] += 1
                    # Missing parent documents can still have real subcollections.
                    walk(child)

    walk()
    return {"format": "cbt-firestore-rest-v1", "project": PROJECT,
            "readTime": read_time, "counts": paths, "documents": documents}


def main():
    token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()

    def call(resource, body):
        data = None if body is None else json.dumps(body).encode()
        request = Request(API + resource, data=data, headers={
            "Authorization": "Bearer " + token, "Content-Type": "application/json"})
        with urlopen(request, timeout=60) as response:
            return json.load(response)

    archive = export_snapshot(call)
    private = Path.home() / ".school-cbt-private"
    private.mkdir(mode=0o700, exist_ok=True)
    if private.is_symlink() or private.stat().st_mode & 0o077:
        raise RuntimeError("Export directory must be private to the current user")
    payload = json.dumps(archive, ensure_ascii=False, separators=(",", ":")).encode()
    with tempfile.NamedTemporaryFile(dir=private, prefix="cbt-", suffix=".partial", delete=False) as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    final = Path(f.name).with_suffix(".json")
    os.rename(f.name, final)
    print("Private snapshot:", final)
    print("Read time:", archive["readTime"])
    print("Collection paths:", len(archive["counts"]), "Documents:", len(archive["documents"]))
    print("SHA-256:", hashlib.sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
