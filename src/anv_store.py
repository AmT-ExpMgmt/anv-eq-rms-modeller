"""
anv_store.py - small SQLite library for the ANV EQ Quote Desk.

One row per account/quote. Heavy parts (location tables, results) are stored zlib-compressed JSON. API keys are NEVER
written: callers strip them first (see strip_secrets). Backup/restore is plain JSON so a library survives a redeploy.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id          TEXT PRIMARY KEY,
    account_key TEXT,
    layer       TEXT,
    edm_name    TEXT,
    status      TEXT,
    created     TEXT,
    updated     TEXT,
    summary     TEXT,
    inputs      BLOB,
    files       BLOB,
    run         BLOB,
    results     BLOB
)
"""
BLOB_COLS = ("inputs", "files", "run", "results")
META_COLS = ("id", "account_key", "layer", "edm_name", "status", "created", "updated", "summary")


# ---------------------------------------------------------------------------
# JSON that survives non-string dict keys, tuples, NaN and numpy scalars
# ---------------------------------------------------------------------------
def _enc(o):
    if isinstance(o, dict):
        if all(isinstance(k, str) for k in o):
            return {k: _enc(v) for k, v in o.items()}
        return {"__d__": [[_enc(k), _enc(v)] for k, v in o.items()]}
    if isinstance(o, tuple):
        return {"__t__": [_enc(v) for v in o]}
    if isinstance(o, (list, set)):
        return [_enc(v) for v in o]
    if isinstance(o, (str, int, float, bool)) or o is None:
        return o
    if isinstance(o, (bytes, bytearray)):
        return {"__b__": base64.b64encode(bytes(o)).decode("ascii")}
    if hasattr(o, "item"):                                  # numpy scalar
        try:
            return _enc(o.item())
        except Exception:                                   # noqa: BLE001
            pass
    if hasattr(o, "isoformat"):
        return o.isoformat()
    return str(o)


def _dec(o):
    if isinstance(o, dict):
        if set(o) == {"__d__"}:
            return {_dec(k) if not isinstance(k, list) else tuple(_dec(k)): _dec(v) for k, v in o["__d__"]}
        if set(o) == {"__t__"}:
            return tuple(_dec(v) for v in o["__t__"])
        if set(o) == {"__b__"}:
            return base64.b64decode(o["__b__"])
        return {k: _dec(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_dec(v) for v in o]
    return o


def pack(obj) -> bytes:
    return zlib.compress(json.dumps(_enc(obj), separators=(",", ":")).encode("utf-8"), 6)


def unpack(blob):
    if not blob:
        return None
    return _dec(json.loads(zlib.decompress(blob).decode("utf-8")))


def strip_secrets(obj):
    """Deep copy without anything that looks like a credential."""
    bad = {"api_key", "creds", "key", "riskdata_key", "riskmodeler_key", "grouping_key", "hazard_key", "xlsx"}
    if isinstance(obj, dict):
        return {k: strip_secrets(v) for k, v in obj.items() if k not in bad}
    if isinstance(obj, (list, tuple)):
        return [strip_secrets(v) for v in obj]
    return obj


def now_iso() -> str:
    # microseconds: two saves in the same second must still order correctly when copies are compared
    return datetime.now().isoformat(timespec="microseconds")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_temp(p) -> bool:
    """True if the folder is in a temp area that is cleared on restart / redeploy."""
    try:
        rp = str(Path(p).resolve())
        roots = {str(Path(tempfile.gettempdir()).resolve()), "/tmp", "/var/tmp", "/dev/shm"}
        return any(rp == r or rp.startswith(r.rstrip("/") + "/") for r in roots)
    except Exception:                                        # noqa: BLE001
        return False


def _side_by_side(fn, items, workers: int = 8) -> list:
    """[fn(x) for x in items], several at a time: file work on a network share is mostly waiting."""
    items = list(items)
    if len(items) < 2:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        return list(pool.map(fn, items))


def results_usable(res) -> bool:
    """True if a saved results state has what the results screen needs."""
    return (isinstance(res, dict) and res.get("stage") == "done" and isinstance(res.get("bundle"), dict)
            and isinstance(res.get("quote_data"), dict) and res.get("quote_id") not in (None, ""))


# ---------------------------------------------------------------------------
# Run archive: one timestamped folder per account run.
#   <root>/<AccountKey>/<YYYY-MM-DD_HHMMSS>/   ACC.csv, LOC.csv, inputs.json, run.json, results.json,
#                                              run_metadata.json, record.json (used to restore the library)
# <root> is the Posit Connect output share when it is mounted and writable, else a local folder.
# ---------------------------------------------------------------------------
SHARE_ROOT = "/mnt/from-posit/content/anv-eq-rms-modeller"


def _writable_dir(p) -> bool:
    return _try_write(p)[0]


def _try_write(p, create: bool = True) -> tuple:
    """-> (ok, error text). Creates the folder (unless create=False) and writes + deletes a probe file."""
    try:
        p = Path(p)
        if create:
            p.mkdir(parents=True, exist_ok=True)
        probe = p / (".write_test_" + uuid.uuid4().hex[:6])
        probe.write_text("ok")
        probe.unlink()
        return True, ""
    except Exception as exc:                                 # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _safe_name(text: str, default: str = "Account") -> str:
    t = re.sub(r"[^A-Za-z0-9._-]+", "_", str(text or "").strip()).strip("._")
    return t[:60] or default


def _atomic_write(path: Path, data) -> None:
    """Write to a unique temp file, then rename: a reader never sees half a file, two writers never share a temp."""
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    if isinstance(data, str):
        data = data.encode("utf-8")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except Exception:                                    # noqa: BLE001
            pass
        raise


# ---------------------------------------------------------------------------
# Vault: one self-checking file per account (<root>/_library/<id>.rec + <id>.meta.json).
# The .rec holds the WHOLE account (inputs, files, run, results) with a SHA-256 of its contents, so a truncated or
# damaged copy is detected instead of silently loading as "no results". Writes are atomic and read back to confirm.
# ---------------------------------------------------------------------------
class Vault:
    MAGIC = b"ANVREC1"

    def __init__(self, root):
        self.root = Path(root)
        self.dir = self.root / "_library"
        self.gone = self.dir / "_deleted"

    def _rec(self, i):
        return self.dir / f"{i}.rec"

    def _meta(self, i):
        return self.dir / f"{i}.meta.json"

    @classmethod
    def _parse(cls, data: bytes):
        head, sep, rest = data.partition(b"\n")
        if head != cls.MAGIC or not sep:
            return None
        digest, sep, body = rest.partition(b"\n")
        if not sep or _sha(body).encode("ascii") != digest:
            return None
        return json.loads(zlib.decompress(body).decode("utf-8"))

    def read(self, acct_id: str):
        """The verified account row, or None if missing / damaged."""
        try:
            return self._parse(self._rec(acct_id).read_bytes())
        except Exception:                                    # noqa: BLE001
            return None

    @staticmethod
    def pack_row(row: dict) -> tuple:
        """(body, digest) of an account row: the same for every folder, so it is worked out once."""
        body = zlib.compress(json.dumps(row, separators=(",", ":")).encode("utf-8"), 6)
        return body, _sha(body)

    def write(self, row: dict, packed: tuple | None = None) -> tuple:
        """-> (ok, message). Writes atomically, then reads the file back and checks it before reporting success."""
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            body, digest = packed or self.pack_row(row)
            path = self._rec(row["id"])
            _atomic_write(path, self.MAGIC + b"\n" + digest.encode("ascii") + b"\n" + body)
            back = self._parse(path.read_bytes())
            if back is None or back.get("updated") != row.get("updated") or back.get("id") != row["id"]:
                return False, "the copy written could not be read back correctly"
            meta = {k: row.get(k) for k in ("id", "account_key", "layer", "edm_name", "status", "created", "updated")}
            try:
                meta["summary"] = json.loads(row.get("summary") or "{}")
            except ValueError:
                meta["summary"] = {}
            meta["has_results"] = bool(row.get("results"))
            meta["rec_sha"], meta["saved"] = digest, now_iso()
            _atomic_write(self._meta(row["id"]), json.dumps(meta))
            return True, ""
        except Exception as exc:                             # noqa: BLE001
            return False, f"{type(exc).__name__}: {exc}"

    def metas(self, only: str | None = None) -> dict:
        """{id: meta} for every account whose .rec file is present (just one account if `only` is given)."""
        def read(p):
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:                                # noqa: BLE001
                return {}
        try:
            if only:
                files, have = [self._meta(only)], ({only} if self._rec(only).exists() else set())
            else:                                            # one look at the folder, then the small files side by side (it may be a network share)
                names = os.listdir(self.dir)
                files = [self.dir / n for n in names if n.endswith(".meta.json")]
                have = {n[:-4] for n in names if n.endswith(".rec")}
        except Exception:                                    # noqa: BLE001
            return {}
        return {m["id"]: m for m in _side_by_side(read, files) if m.get("id") in have and m.get("updated")}

    def tombs(self) -> dict:
        out = {}
        try:
            for p in self.gone.glob("*.tomb"):
                try:
                    t = json.loads(p.read_text(encoding="utf-8"))
                    out[t["id"]] = t["deleted"]
                except Exception:                            # noqa: BLE001
                    continue
        except Exception:                                    # noqa: BLE001
            pass
        return out

    def tombstone(self, acct_id: str, when: str | None = None) -> bool:
        """Mark deleted so no other copy of the library brings it back. The file is kept (recoverable) in _deleted."""
        try:
            self.gone.mkdir(parents=True, exist_ok=True)
            _atomic_write(self.gone / f"{acct_id}.tomb", json.dumps({"id": acct_id, "deleted": when or now_iso()}))
            for p in (self._rec(acct_id), self._meta(acct_id)):
                try:
                    if p.suffix == ".rec":
                        os.replace(p, self.gone / p.name)
                    else:
                        p.unlink()
                except FileNotFoundError:
                    pass
            return True
        except Exception:                                    # noqa: BLE001
            return False

    def untomb(self, acct_id: str) -> None:
        try:
            (self.gone / f"{acct_id}.tomb").unlink()
        except Exception:                                    # noqa: BLE001
            pass


class Archive:
    """Timestamped per-run folders + the vault copies. The shared folder is used when it works; this server keeps its
    own mirrors in every writable local folder it can find, so a partial wipe never loses an account."""

    SHARE_NAME = "anv-eq-rms-modeller"

    def __init__(self, share_root: str | None = None, local_root: str | Path | None = None):
        saved = self._read_saved_share(local_root)
        self.configured = share_root or os.environ.get("ANV_ARCHIVE_DIR") or saved or None   # an explicit choice
        self.share_root = Path(self.configured or SHARE_ROOT)
        self.local_root = Path(local_root) if local_root else Path(tempfile.gettempdir()) / "anv_quote_desk" / "runs"
        self.root = self.share_root
        self.on_share = True
        self.share_created = False           # True if the shared folder did not exist and we had to create it
        self.share_error = ""                # why the shared folder cannot be used (empty when it works)
        self.local_roots = [self.local_root]
        self._checked = 0.0
        self.refresh()

    def share_candidates(self) -> list:
        """An explicit choice is used alone (never guessed around). Otherwise the standard path and its usual twins."""
        if self.configured:
            return [Path(self.configured)]
        out = [Path(SHARE_ROOT)]
        for alt in (f"/mnt/to-posit/content/{self.SHARE_NAME}", f"/mnt/posit-connect/content/{self.SHARE_NAME}",
                    f"/mnt/PositConnect/content/{self.SHARE_NAME}"):
            if Path(alt) not in out:
                out.append(Path(alt))
        return out

    @staticmethod
    def _saved_file(local_root):
        base = Path(local_root) if local_root else Path(tempfile.gettempdir()) / "anv_quote_desk" / "runs"
        return base / "_library" / "share_path.txt"

    def _read_saved_share(self, local_root) -> str:
        try:
            return self._saved_file(local_root).read_text(encoding="utf-8").strip()
        except Exception:                                    # noqa: BLE001
            return ""

    def set_share(self, path: str) -> tuple:
        """Use this folder as the shared folder (remembered locally). -> (ok, error text).
        The old setting is kept if the new folder does not work."""
        path = (path or "").strip()
        if not path:
            return False, "Enter a folder path."
        ok, err = _try_write(Path(path))
        if not ok:
            return False, err
        self.configured, self.share_root = path, Path(path)
        self.refresh()
        try:
            f = self._saved_file(self.local_root)
            f.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(f, path)
        except Exception:                                    # noqa: BLE001
            pass
        return self.on_share, self.share_error

    def refresh(self) -> None:
        """Re-test the share (it can be unmounted at any time) and pick the folder to use."""
        errs, chosen = [], None
        for cand in self.share_candidates():
            existed = cand.exists()
            ok, err = _try_write(cand)
            if ok:
                chosen = (cand, not existed)
                break
            errs.append(f"{cand}: {err}")
        if chosen:
            self.share_root, created = chosen
            self.root, self.on_share, self.share_error = self.share_root, True, ""
            if created:
                self.share_created = True
        else:
            self.share_root = self.share_candidates()[0]
            self.on_share, self.share_error = False, " | ".join(errs)
        roots, seen = [], set()
        extras = [self.local_root, Path.cwd() / ".anv_quote_desk" / "runs",
                  Path.home() / ".anv_quote_desk" / "runs", Path(tempfile.gettempdir()) / "anv_quote_desk" / "runs"]
        for p in extras:
            try:
                key = str(p.resolve())
            except Exception:                                # noqa: BLE001
                key = str(p)
            if key in seen or not _writable_dir(p):
                continue
            seen.add(key)
            roots.append(p)
        if not roots:
            roots = [self.local_root]
        self.local_roots, self.local_root = roots, roots[0]
        if not self.on_share:
            self.root = self.local_root
        self._checked = time.time()

    @property
    def label(self) -> str:
        return (f"{self.root} ({'shared folder' if self.on_share else 'LOCAL fallback - shared folder not available'})")

    @property
    def share_suspect(self) -> bool:
        """True if the shared folder had to be created AND none of its parents is a mount point - it may then be an
        ordinary local folder rather than the real share."""
        if not self.share_created or not self.on_share:
            return False
        try:
            return not any(os.path.ismount(str(p)) for p in self.share_root.parents if str(p) != "/")
        except Exception:                                    # noqa: BLE001
            return False

    def ensure(self, max_age: float = 20.0) -> None:
        """Re-test the share if the last test is older than max_age seconds."""
        if time.time() - self._checked >= max_age:
            self.refresh()

    def vaults(self) -> list:
        """[(name, Vault)]: the shared folder (when reachable) plus a copy in each local folder on this server."""
        out = []
        if self.on_share:
            out.append(("shared", Vault(self.share_root)))
        for n, p in enumerate(self.local_roots):
            out.append(("local" if n == 0 else f"local{n + 1}", Vault(p)))
        return out

    def _marker(self, root) -> Path:
        return Path(root) / "_library" / ".legacy_import_done"

    def legacy_done(self) -> bool:
        return self._marker(self.share_root if self.on_share else self.local_root).exists()

    def mark_legacy_done(self) -> None:
        for _name, v in self.vaults():
            try:
                v.dir.mkdir(parents=True, exist_ok=True)
                _atomic_write(self._marker(v.root), now_iso())
            except Exception:                                # noqa: BLE001
                pass

    @staticmethod
    def scan_writable(roots=("/mnt", "/srv", "/data", "/shared"), depth: int = 2, limit: int = 25) -> list:
        """Folders on this server that can be written to, found under the usual mount locations (not temp folders)."""
        found = []

        def walk(p: Path, d: int):
            if len(found) >= limit:
                return
            try:
                kids = sorted(x for x in p.iterdir() if x.is_dir() and not x.name.startswith("."))
            except Exception:                                # noqa: BLE001
                return
            for k in kids:
                if len(found) >= limit:
                    return
                if _try_write(k, create=False)[0]:
                    found.append({"path": str(k), "mount": os.path.ismount(str(k))})
                if d + 1 < depth:
                    walk(k, d + 1)
        for r in roots:
            if Path(r).is_dir():
                walk(Path(r), 0)
        return found

    def diagnose(self, mnt_root: str = "/mnt", mount_prefixes: tuple = ("/mnt", "/srv", "/data")) -> dict:
        """Everything needed to say WHY the shared folder is not usable. Never raises."""
        d = {"path": str(self.share_candidates()[0]), "candidates": [str(c) for c in self.share_candidates()],
             "explicit": bool(self.configured), "ok": self.on_share, "error": self.share_error, "mnt": [], "mounts": [],
             "user": "", "verdict": ""}
        try:
            uid, gid = os.getuid(), os.getgid()
            try:
                import pwd
                name = pwd.getpwuid(uid).pw_name
            except Exception:                                # noqa: BLE001
                name = "?"
            d["user"] = f"{name} (uid {uid}, gid {gid})"
        except Exception:                                    # noqa: BLE001
            d["user"] = "unknown"
        target = Path(d["path"])
        chain = []
        for p in [target, *target.parents]:
            if str(p) == "/":
                break
            chain.append(p)
        near = next((p for p in chain if p.exists()), None)
        d["exists"] = target.exists()
        d["nearest"] = str(near) if near else "/"
        try:
            st_ = (near or Path("/")).stat()
            d["nearest_mode"] = oct(st_.st_mode & 0o777)
            d["nearest_owner"] = f"uid {st_.st_uid}, gid {st_.st_gid}"
        except Exception:                                    # noqa: BLE001
            d["nearest_mode"] = d["nearest_owner"] = "?"
        d["nearest_is_mount"] = bool(near and near.is_dir() and os.path.ismount(str(near)))
        try:
            for e in sorted(Path(mnt_root).iterdir()):
                d["mnt"].append({"name": str(e), "dir": e.is_dir(), "mount": os.path.ismount(str(e)),
                                 "writable": os.access(str(e), os.W_OK)})
        except Exception:                                    # noqa: BLE001
            d["mnt"] = []
        try:
            for line in Path("/proc/mounts").read_text().splitlines():
                parts = line.split()
                if len(parts) >= 3 and (parts[1].startswith(tuple(mount_prefixes)) or parts[2] in ("cifs", "nfs", "nfs4", "smb3")):
                    d["mounts"].append(f"{parts[1]}  ({parts[2]}, {'read-only' if 'ro' in parts[3].split(',') else 'read-write'})")
        except Exception:                                    # noqa: BLE001
            pass
        ok, err = _try_write(target, create=True) if not self.on_share else (True, "")
        d["write_error"] = err
        perm = any(w in err for w in ("ermission", "ead-only", "EACCES", "EROFS"))
        if self.on_share:
            d["verdict"] = "The shared folder is connected and writable."
        elif (d["exists"] or d["nearest_is_mount"]) and perm:
            d["verdict"] = (f"The folder is there, but this app ({d['user']}) is not allowed to write to it "
                            "(permissions or a read-only mount). The share's write permission has to be granted to "
                            "the account Connect runs content as.")
        elif not d["exists"] and not d["nearest_is_mount"] and not d["mnt"] and not d["mounts"]:
            d["verdict"] = ("Nothing is mounted under /mnt inside this app's environment, so the share is not "
                            "attached to Posit Connect content processes. The Connect administrator has to mount it "
                            "for the application environment (a mount on the Connect server alone is not enough).")
        elif not d["exists"] and not d["nearest_is_mount"]:
            d["verdict"] = (f"The folder does not exist in this app's environment, and the nearest folder that does "
                            f"({d['nearest']}) is not the share. The share is not mounted at this path - compare it "
                            "with what IS mounted (listed below) and either use that path or have the mount added.")
        else:
            d["verdict"] = "The shared folder could not be written to - see the error below."
        return d

    @staticmethod
    def new_stamp() -> str:
        return datetime.now().strftime("%Y-%m-%d_%H%M%S")

    def write_run(self, account_key: str, stamp: str, *, record: dict | None = None, files: dict | None = None,
                  inputs=None, run=None, results=None, meta: dict | None = None) -> Path | None:
        """Write/refresh one run folder. Never raises: returns the folder, or None if nothing could be written."""
        for attempt in (0, 1):
            try:
                if attempt:
                    self.refresh()
                folder = self.root / _safe_name(account_key) / stamp
                folder.mkdir(parents=True, exist_ok=True)
                files = files or {}
                todo = [(n, files[k]) for n, k in (("ACC.csv", "acc_csv"), ("LOC.csv", "loc_csv")) if files.get(k)]
                todo += [(n, json.dumps(_enc(o), indent=1)) for n, o in (("inputs.json", inputs), ("run.json", run), ("results.json", results))
                         if o is not None]
                _side_by_side(lambda nd: _atomic_write(folder / nd[0], nd[1]), todo)
                m = dict(meta or {})
                m.update({"account_key": account_key, "run_stamp": stamp, "saved": now_iso(),
                          "location": "shared" if self.on_share else "local"})
                _atomic_write(folder / "run_metadata.json", json.dumps(m, indent=1))
                if record is not None:                       # written last: its presence marks a complete folder
                    _atomic_write(folder / "record.json", json.dumps(record))
                return folder
            except Exception:                                # noqa: BLE001
                continue
        return None

    def records(self):
        """Yield (path, record) for every record.json in the active root, newest folder first."""
        try:
            paths = sorted(self.root.glob("*/*/record.json"), key=lambda p: p.parent.name, reverse=True)
        except Exception:                                    # noqa: BLE001
            return
        for p in paths:
            try:
                yield p, json.loads(p.read_text(encoding="utf-8"))
            except Exception:                                # noqa: BLE001
                continue

    def build_backup(self) -> bytes:
        """All record.json files merged into one library backup (the newest copy of each account wins)."""
        best: dict = {}
        for _p, rec in self.records():
            if rec.get("format") != "anv-quote-library":
                continue
            for r in rec.get("accounts", []):
                cur = best.get(r["id"])
                if cur is None or (r.get("updated") or "") > (cur.get("updated") or ""):
                    best[r["id"]] = r
        return json.dumps({"format": "anv-quote-library", "version": 1, "exported": now_iso(),
                           "accounts": list(best.values())}).encode("utf-8")


# ---------------------------------------------------------------------------
class Store:
    def __init__(self, folder: str | None = None):
        base, self.location_kind = self._pick_folder(folder)
        self.path = base / "quote_library.sqlite3"
        with self._cx() as cx:
            cx.execute(SCHEMA)

    @property
    def durable(self) -> bool:
        """True only for a folder that is not a temp area. (An app folder still goes with a redeploy.)"""
        return self.location_kind in ("configured", "home folder")

    @property
    def kind_note(self) -> str:
        return {"configured": "permanent folder you set", "home folder": "home folder",
                "app folder": "app folder - kept across restarts, lost on a redeploy",
                "temporary folder": "TEMPORARY folder - cleared on restart or redeploy"}.get(self.location_kind, "")

    @staticmethod
    def _pick_folder(folder):
        """A folder you configured is always honoured; otherwise the first writable NON-temp folder (a home folder of
        /tmp counts as temp)."""
        cands = [(folder, "configured"), (os.environ.get("ANV_STORE_DIR"), "configured"),
                 (str(Path.home() / ".anv_quote_desk"), "home folder"),
                 (str(Path.cwd() / ".anv_quote_desk"), "app folder"),
                 (str(Path(tempfile.gettempdir()) / "anv_quote_desk"), "temporary folder")]
        working = []
        for c, kind in cands:
            if not c:
                continue
            if _try_write(Path(c))[0]:
                working.append((Path(c), "temporary folder" if _is_temp(c) else kind, kind))
        if not working:
            raise RuntimeError("No writable folder found for the quote library.")
        for p, shown, orig in working:
            if orig == "configured":
                return p, shown
        for p, shown, orig in working:
            if shown != "temporary folder":
                return p, shown
        return working[0][0], working[0][1]

    def _cx(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)      # the folder / file can be removed while we run
        except Exception:                                            # noqa: BLE001
            pass
        cx = sqlite3.connect(str(self.path), timeout=30)
        cx.execute(SCHEMA)                                           # IF NOT EXISTS: a deleted database file self-heals
        cx.row_factory = sqlite3.Row
        return _Ctx(cx)

    # ---- write ----
    def new_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def upsert(self, acct_id: str, **kw) -> str:
        """Insert or update (retries if another process holds the database for a moment)."""
        acct_id = acct_id or self.new_id()
        for attempt in range(4):
            try:
                return self._upsert(acct_id, **kw)
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() and attempt < 3:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise
        return acct_id

    def _upsert(self, acct_id: str, *, account_key="", layer="", edm_name="", status="Draft", summary=None,
                inputs=None, files=None, run=None, results=None) -> str:
        """Insert or update. Blob args left as None are kept as they are on update."""
        now = now_iso()
        with self._cx() as cx:
            cur = cx.execute("SELECT id, updated FROM accounts WHERE id=?", (acct_id,)).fetchone()
            if cur is not None and (cur["updated"] or "") >= now:      # never let a copy go backwards in time
                try:
                    now = (datetime.fromisoformat(cur["updated"]) + timedelta(microseconds=1)).isoformat(
                        timespec="microseconds")
                except ValueError:
                    pass
            vals = {"account_key": account_key, "layer": layer, "edm_name": edm_name, "status": status,
                    "summary": json.dumps(summary or {}), "updated": now}
            blobs = {"inputs": inputs, "files": files, "run": run, "results": results}
            if cur is None:
                cx.execute("INSERT INTO accounts (id, created) VALUES (?, ?)", (acct_id, now))
            sets = ", ".join(f"{k}=?" for k in vals)
            cx.execute(f"UPDATE accounts SET {sets} WHERE id=?", (*vals.values(), acct_id))
            for k, v in blobs.items():
                if v is not None:
                    cx.execute(f"UPDATE accounts SET {k}=? WHERE id=?", (pack(v), acct_id))
        return acct_id

    def clear_part(self, acct_id: str, part: str) -> None:
        """Empty one stored part (a new run starts). Bumps `updated` so the change reaches every other copy."""
        if part in BLOB_COLS:
            with self._cx() as cx:
                cur = cx.execute("SELECT updated FROM accounts WHERE id=?", (acct_id,)).fetchone()
                now = now_iso()
                if cur is not None and (cur["updated"] or "") >= now:
                    try:
                        now = (datetime.fromisoformat(cur["updated"]) + timedelta(microseconds=1)).isoformat(
                            timespec="microseconds")
                    except ValueError:
                        pass
                cx.execute(f"UPDATE accounts SET {part}=NULL, updated=? WHERE id=?", (now, acct_id))

    def delete(self, acct_id: str, archive: "Archive | None" = None) -> None:
        """Delete from the library. With an archive, also leaves a tombstone so no other copy resurrects it."""
        with self._cx() as cx:
            cx.execute("DELETE FROM accounts WHERE id=?", (acct_id,))
        if archive is not None:
            for _name, v in archive.vaults():
                v.tombstone(acct_id)

    # ---- read ----
    def list(self) -> list[dict]:
        with self._cx() as cx:
            rows = cx.execute(f"SELECT {', '.join(META_COLS)}, (results IS NOT NULL AND length(results) > 0) "
                              "AS has_results FROM accounts ORDER BY updated DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["summary"] = json.loads(d.get("summary") or "{}")
            except ValueError:
                d["summary"] = {}
            out.append(d)
        return out

    def get(self, acct_id: str) -> dict | None:
        with self._cx() as cx:
            r = cx.execute("SELECT * FROM accounts WHERE id=?", (acct_id,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        try:
            d["summary"] = json.loads(d.get("summary") or "{}")
        except ValueError:
            d["summary"] = {}
        d["_damaged"] = []
        for k in BLOB_COLS:
            try:
                d[k] = unpack(d.get(k))
            except Exception:                                # noqa: BLE001  (a damaged blob must not lose the rest)
                d[k] = None
                d["_damaged"].append(k)                      # ...but it is reported, never silently "no results"
        return d

    def duplicate(self, acct_id: str) -> str | None:
        src = self.get(acct_id)
        if not src or not src.get("inputs"):
            return None
        new = self.new_id()
        self.upsert(new, account_key=src["account_key"], layer=src["layer"], status="Draft", inputs=src["inputs"])
        return new

    def export_row(self, acct_id: str) -> dict | None:
        """The full account row (blobs base64-encoded) - what the vault stores."""
        with self._cx() as cx:
            r = cx.execute("SELECT * FROM accounts WHERE id=?", (acct_id,)).fetchone()
        if r is None:
            return None
        r = dict(r)
        for k in BLOB_COLS:
            r[k] = base64.b64encode(r[k]).decode("ascii") if r.get(k) else None
        return r

    def export_one(self, acct_id: str) -> dict | None:
        """One account in the same format as export_all, so a run folder (or a downloaded backup) can restore it."""
        r = self.export_row(acct_id)
        if r is None:
            return None
        return {"format": "anv-quote-library", "version": 1, "exported": now_iso(), "accounts": [r]}

    def export_one_bytes(self, acct_id: str) -> bytes:
        rec = self.export_one(acct_id)
        return json.dumps(rec).encode("utf-8") if rec else b""

    def import_row(self, r: dict) -> None:
        """Insert or fully replace one account from an export_row dict (keeps its own timestamps)."""
        vals = {k: r.get(k) for k in ("account_key", "layer", "edm_name", "status", "created", "updated", "summary")}
        for k in BLOB_COLS:
            vals[k] = base64.b64decode(r[k]) if r.get(k) else None
        with self._cx() as cx:
            if cx.execute("SELECT id FROM accounts WHERE id=?", (r["id"],)).fetchone() is None:
                cx.execute("INSERT INTO accounts (id) VALUES (?)", (r["id"],))
            sets = ", ".join(f"{k}=?" for k in vals)
            cx.execute(f"UPDATE accounts SET {sets} WHERE id=?", (*vals.values(), r["id"]))

    def check_results(self, acct_id: str) -> str:
        """'ok' | 'missing' | 'damaged' - reads the stored results back and checks they are usable."""
        with self._cx() as cx:
            r = cx.execute("SELECT results FROM accounts WHERE id=?", (acct_id,)).fetchone()
        if r is None or not r["results"]:
            return "missing"
        try:
            return "ok" if results_usable(unpack(r["results"])) else "damaged"
        except Exception:                                    # noqa: BLE001
            return "damaged"

    def push(self, archive: "Archive", acct_id: str) -> dict:
        """Write one account to every vault and confirm it.
        -> {'shared': True|False|None (None = not reachable, not attempted), 'local': True if ANY server copy worked,
            'copies': number of confirmed copies, 'error': str}"""
        res = {"shared": None, "local": False, "copies": 0, "error": ""}
        row = self.export_row(acct_id)
        if row is None:
            res["error"] = "account not found in the library"
            return res
        archive.ensure()
        vaults, packed = archive.vaults(), Vault.pack_row(row)
        for (name, v), (ok, msg) in zip(vaults, _side_by_side(lambda nv: nv[1].write(row, packed), vaults)):
            if name == "shared":
                res["shared"] = ok
            elif ok:
                res["local"] = True
            if ok:
                res["copies"] += 1
                v.untomb(acct_id)
            else:
                res["error"] = (res["error"] + f" {name} folder: {msg}").strip()
        return res

    def sync(self, archive: "Archive", only: str | None = None) -> dict:
        """Bring the database and the vaults level, newest copy of each account winning, in both directions.
        Never raises. -> report with 'pulled', 'pushed', 'removed', 'unreadable', 'errors', 'state' ({id: where})."""
        rep = {"pulled": 0, "pushed": 0, "removed": 0, "unreadable": [], "errors": [], "state": {},
               "share": True, "at": now_iso()}
        try:
            archive.ensure()
            rep["share"] = archive.on_share
            vaults = archive.vaults()
            by_name = dict(vaults)
            db = {r["id"]: r for r in self.list() if not only or r["id"] == only}
            looked = _side_by_side(lambda nv: (nv[1].metas(only), nv[1].tombs()), vaults)
            vm = {n: got[0] for (n, _v), got in zip(vaults, looked)}
            vt = {n: got[1] for (n, _v), got in zip(vaults, looked)}
            tombs = {}
            for t_ in vt.values():
                for i, t in t_.items():
                    if not only or i == only:
                        tombs[i] = max(tombs.get(i, ""), t)
            for i, t in list(tombs.items()):
                copies = [m[i]["updated"] for m in vm.values() if i in m] + ([db[i]["updated"]] if i in db else [])
                if copies and max(copies) > t:                # saved again after the delete: the later save wins
                    for _n, v in vaults:
                        v.untomb(i)
                    tombs.pop(i)
                    continue
                if i in db:                                   # deleted somewhere: delete here too
                    self.delete(i)
                    db.pop(i)
                    rep["removed"] += 1
                for n, v in vaults:                           # and make sure EVERY vault knows (e.g. made while offline)
                    if vt[n].get(i, "") < t or i in vm[n]:
                        v.tombstone(i, when=t)
                        vm[n].pop(i, None)
            ids = {i for m in vm.values() for i in m if not only or i == only}
            for i in ids:                                    # ---- pull anything newer / missing here
                cands = sorted(((m[i]["updated"], n) for n, m in vm.items() if i in m), reverse=True)
                if i in tombs and tombs[i] >= cands[0][0]:
                    continue
                cur = db.get(i)
                have = (cur["updated"] or "") if cur else None
                if have is not None and have >= cands[0][0]:
                    continue
                got = False
                for upd, n in cands:
                    if have is not None and have >= upd:
                        break
                    row = by_name[n].read(i)
                    if row:
                        self.import_row(row)
                        rep["pulled"] += 1
                        got = True
                        break
                if not got:
                    rep["unreadable"].append(i)
            db = {r["id"]: r for r in self.list() if not only or r["id"] == only}
            for i, cur in db.items():                        # ---- push anything the vaults lack / have older
                if i in tombs and tombs[i] >= (cur["updated"] or ""):
                    continue
                row = None
                for n, v in vaults:
                    m = vm[n].get(i)
                    if m is not None and (m["updated"] or "") >= (cur["updated"] or ""):
                        continue
                    row = row or self.export_row(i)
                    ok, msg = v.write(row)
                    if ok:
                        rep["pushed"] += 1
                        vm[n][i] = {"id": i, "updated": row["updated"]}
                    else:
                        rep["errors"].append(f"{n} folder: {msg}")
            for i, cur in db.items():
                where = [n for n in vm if i in vm[n] and (vm[n][i]["updated"] or "") >= (cur["updated"] or "")]
                rep["state"][i] = "shared" if "shared" in where else ("local" if where else "none")
            if not only:
                rep["counts"] = {n: len(m) for n, m in vm.items()}
        except Exception as exc:                             # noqa: BLE001
            rep["errors"].append(f"{type(exc).__name__}: {exc}")
        return rep

    def repair(self, archive: "Archive", acct_id: str) -> bool:
        """Replace a damaged library entry with a verified copy from the shared folder / this server's vaults."""
        with self._cx() as cx:
            cur = cx.execute("SELECT updated FROM accounts WHERE id=?", (acct_id,)).fetchone()
        have = (cur["updated"] or "") if cur else ""
        for _name, v in archive.vaults():
            row = v.read(acct_id)
            if not row or (row.get("updated") or "") < have:       # never replace newer work with an older copy
                continue
            try:
                for k in BLOB_COLS:
                    if row.get(k):
                        unpack(base64.b64decode(row[k]))
            except Exception:                                # noqa: BLE001
                continue
            self.import_row(row)
            return True
        return False

    def deep_check(self, archive: "Archive") -> dict:
        """Read every account back, repair what can be repaired, verify every vault file, then sync."""
        rep = {"checked": 0, "damaged": [], "repaired": [], "unrepaired": [], "sync": None}
        for r in self.list():
            rep["checked"] += 1
            label = r.get("account_key") or r["id"]
            bad = list(self.get(r["id"]).get("_damaged") or [])
            if not bad and r.get("status") == "Complete" and self.check_results(r["id"]) != "ok":
                bad.append("results")
            if bad:
                rep["damaged"].append(label)
                (rep["repaired"] if self.repair(archive, r["id"]) else rep["unrepaired"]).append(label)
        rep["vault_fixed"], rep["vault_bad"] = [], []
        for n, v in archive.vaults():                        # verify the copies in every folder too
            for i in v.metas():
                if v.read(i) is not None:
                    continue
                row = self.export_row(i)
                ok, _msg = v.write(row) if row else (False, "")
                (rep["vault_fixed"] if ok else rep["vault_bad"]).append(f"{n}: {(row or {}).get('account_key') or i}")
        rep["sync"] = self.sync(archive)
        return rep

    def import_legacy(self, archive: "Archive") -> dict:
        """One-off: merge the older per-run record.json folders (pre-vault versions) into the library."""
        rep = {"scanned": 0, "added": 0, "updated": 0}
        roots = {str(archive.share_root): archive.share_root}
        for lr in archive.local_roots:
            roots[str(lr)] = lr
        for root in roots.values():
            try:
                paths = sorted(Path(root).glob("*/*/record.json"), key=lambda p: p.parent.name, reverse=True)
            except Exception:                                # noqa: BLE001
                continue
            for p in paths:
                try:
                    rec = json.loads(p.read_text(encoding="utf-8"))
                except Exception:                            # noqa: BLE001
                    continue
                if rec.get("format") != "anv-quote-library":
                    continue
                for r in rec.get("accounts", []):
                    rep["scanned"] += 1
                    with self._cx() as cx:
                        cur = cx.execute("SELECT updated FROM accounts WHERE id=?", (r["id"],)).fetchone()
                    if cur is not None and (cur["updated"] or "") >= (r.get("updated") or ""):
                        continue
                    self.import_row(r)
                    rep["updated" if cur is not None else "added"] += 1
        return rep

    def archive_run(self, archive: "Archive", acct_id: str, stamp: str) -> Path | None:
        """Write the saved account as a timestamped run folder (see Archive)."""
        rec = self.get(acct_id)
        if not rec:
            return None
        return archive.write_run(
            rec.get("account_key") or "Account", stamp, record=self.export_one(acct_id), files=rec.get("files"),
            inputs=rec.get("inputs"), run=rec.get("run"), results=rec.get("results"),
            meta={"account_id": acct_id, "layer": rec.get("layer"), "edm_name": rec.get("edm_name"),
                  "status": rec.get("status"), "summary": rec.get("summary")})

    def restore_from_archive(self, archive: "Archive") -> tuple[int, int]:
        """Merge every run folder's record.json back into the library. -> (added, updated)."""
        return self.import_all(archive.build_backup())

    # ---- backup / restore (plain JSON file) ----
    def export_all(self) -> bytes:
        with self._cx() as cx:
            rows = [dict(r) for r in cx.execute("SELECT * FROM accounts").fetchall()]
        for r in rows:
            for k in BLOB_COLS:
                r[k] = base64.b64encode(r[k]).decode("ascii") if r.get(k) else None
        return json.dumps({"format": "anv-quote-library", "version": 1, "exported": now_iso(),
                           "accounts": rows}).encode("utf-8")

    def import_all(self, raw: bytes) -> tuple[int, int]:
        """Merge a backup. Existing rows are replaced only when the backup copy is newer. -> (added, updated)."""
        data = json.loads(raw.decode("utf-8"))
        if data.get("format") != "anv-quote-library":
            raise ValueError("This is not a quote library backup file.")
        added = updated = 0
        with self._cx() as cx:
            for r in data.get("accounts", []):
                cur = cx.execute("SELECT updated FROM accounts WHERE id=?", (r["id"],)).fetchone()
                if cur is not None and (cur["updated"] or "") >= (r.get("updated") or ""):
                    continue
                vals = {k: r.get(k) for k in ("account_key", "layer", "edm_name", "status", "created", "updated",
                                             "summary")}
                for k in BLOB_COLS:
                    vals[k] = base64.b64decode(r[k]) if r.get(k) else None
                if cur is None:
                    cx.execute("INSERT INTO accounts (id) VALUES (?)", (r["id"],))
                    added += 1
                else:
                    updated += 1
                sets = ", ".join(f"{k}=?" for k in vals)
                cx.execute(f"UPDATE accounts SET {sets} WHERE id=?", (*vals.values(), r["id"]))
        return added, updated


class _Ctx:
    def __init__(self, cx):
        self.cx = cx

    def __enter__(self):
        return self.cx

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.cx.commit()
            else:
                self.cx.rollback()
        finally:
            self.cx.close()
        return False
