#!/usr/bin/env python3
"""A film already in the library from before Riparr is asked about before it is ripped.

Riparr turns away a disc it ripped itself by fingerprint. A film that reached the
library some other way has no fingerprint, so its name is compared with the library's
folder names instead (`films.in_library`, tested here without a share), and the disc is
held before the rip to ask. The pipeline half runs the mock drive and share.

Run: python3 server/library-match.test.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

_tmp = tempfile.mkdtemp(prefix="riparr-library-match-test-")
os.environ["RIPARR_DB"] = os.path.join(_tmp, "test.db")
os.environ["RIPARR_APPLIANCE"] = "0"
os.environ["RIPARR_MOCK_FAST"] = "1"
os.environ["RIPARR_MOCK_CONTENT"] = "movie"
os.environ["RIPARR_LIBRARY_MOUNT"] = "/tmp/riparr-mock-share/nas/Media"

from riparr import db, films, platform as P, rip, shares as SH  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s: got %r, wanted %r" % (name, got, want))
        failures.append(name)


LIB = ["Another Film (2004)", "Example Film (1997)", "Example Film (2010)",
       "The Older Film", "Loose File.mkv", "Spaced Out [tmdbid-123]", ".hidden"]

print("The rule")
check("same name and year", films.in_library(["Example Film (1997)"], LIB),
      "Example Film (1997)")
check("the year picks between two of one name",
      films.in_library(["Example Film (2010)"], LIB), "Example Film (2010)")
check("a year that matches neither is not a match",
      films.in_library(["Example Film (1965)"], LIB), None)
check("no year on the disc: the first of that name",
      films.in_library(["Example Film"], LIB), "Example Film (1997)")
check("no year in the library: still a match",
      films.in_library(["The Older Film (1988)"], LIB), "The Older Film")
check("case, spacing and a leading The don't count",
      films.in_library(["OLDER FILM"], LIB), "The Older Film")
check("underscores from a disc label don't count either",
      films.in_library(["ANOTHER_FILM"], LIB), "Another Film (2004)")
check("a film left loose as a file", films.in_library(["Loose File"], LIB),
      "Loose File.mkv")
check("a server's id tag is ignored", films.in_library(["SpacedOut (2001)"], LIB),
      "Spaced Out [tmdbid-123]")
check("a label's bare year is read as the year",
      films.in_library(["Example Film 2010"], LIB), "Example Film (2010)")
check("the second name is tried too",
      films.in_library(["Something Else (1999)", "Another Film"], LIB),
      "Another Film (2004)")
check("part of a name is not a match", films.in_library(["Example"], LIB), None)
check("nothing to compare", films.in_library(["", None], LIB), None)
check("an empty library", films.in_library(["Example Film"], []), None)


# ── the pipeline ──

MOVIES = os.path.join(SH.MOCK_SHARE_ROOT, "nas", "Media", "Movies")


def share_files():
    out = []
    for root, dirs, files in os.walk(SH.MOCK_SHARE_ROOT):
        dirs[:] = [d for d in dirs if d != ".riparr-incoming"]
        out += [os.path.relpath(os.path.join(root, f), SH.MOCK_SHARE_ROOT) for f in files]
    return sorted(out)


def fresh_share(*already):
    shutil.rmtree(SH.MOCK_SHARE_ROOT, ignore_errors=True)
    os.makedirs(os.environ["RIPARR_LIBRARY_MOUNT"], exist_ok=True)
    for row in db.list_shares():
        db.delete_share(row["id"])
    db.conn().execute("DELETE FROM discs")
    db.conn().commit()
    for name in already:
        os.makedirs(os.path.join(MOVIES, name), exist_ok=True)
        with open(os.path.join(MOVIES, name, name + ".mkv"), "w") as f:
            f.write("an old rip")
    return db.add_share("Media", "nas", "Media", None, None, make_default=True)


ejects = []
P.eject = lambda *a, **k: ejects.append(1) or {"ok": True}


def new_job(label):
    os.environ["RIPARR_MOCK_LABEL"] = label
    job_id = db.create_job(state="queued", disc_label=label, fingerprint="fp-" + label)
    return db.get_job(job_id)


def run(job):
    rip._run_job(job)
    j = db.get_job(job["id"])
    if j["state"] == "transferring":
        rip._send_one(j)
        j = db.get_job(job["id"])
    return j


db.init()
db.set("setup_complete", True)
db.set("tv_metadata", False)
db.set("verify_mode", "quick")
db.set("auto_movie", "rip")
db.set("tmdb_api_key", "")

for mode in ("burst", "direct"):
    db.set("transfer_mode", mode)

    print("Not in the library: ripped as before (%s)" % mode)
    fresh_share("Another Film (2004)")
    j = run(new_job("EXAMPLE_FILM"))
    check("filed", j["state"], "done")
    check("beside what was there", share_files(),
          ["nas/Media/Movies/Another Film (2004)/Another Film (2004).mkv",
           "nas/Media/Movies/Example Film/Example Film.mkv"])

    print("Already in the library: asked before the rip (%s)" % mode)
    fresh_share("Example Film (1997)")
    n = len(ejects)
    held = run(new_job("EXAMPLE_FILM"))
    check("waiting", held["state"], "needs_input")
    check("nothing ripped", held.get("local_path"), None)
    check("the disc stays in", len(ejects), n)
    check("where it is, kept", held["library_match"], "Movies/Example Film (1997)")
    check("and said", "Movies/Example Film (1997)" in (held["question"] or ""), True)
    check("nothing filed", share_files(),
          ["nas/Media/Movies/Example Film (1997)/Example Film (1997).mkv"])

    print("Skipping it remembers the disc (%s)" % mode)
    ok, _ = rip.answer(held["id"], skip=True)
    check("skipped", db.get_job(held["id"])["state"], "cancelled")
    check("ejected", len(ejects), n + 1)
    disc = db.get_disc("fp-EXAMPLE_FILM") or {}
    check("remembered under the library's name", disc.get("title"), "Example Film (1997)")
    check("turned away next time", rip._already_have(disc), True)

    print("Ripping it anyway files it (%s)" % mode)
    fresh_share("Example Film (1997)")
    held = run(new_job("EXAMPLE_FILM"))
    check("held", held["state"], "needs_input")
    ok, _ = rip.answer(held["id"], name="Example Film (1997)",
                       title_index=held["chosen_title"])
    check("answered", ok, True)
    j = db.get_job(held["id"])
    check("not asked twice", j["library_match"], None)
    j = run(j)
    check("filed", j["state"], "done")
    check("a second copy beside the first",
          len([f for f in share_files() if f.endswith(".mkv")]), 2)

print("A share that can't be listed doesn't stop the rip")
fresh_share("Example Film (1997)")
_entries = SH.Transport.entries
SH.Transport.entries = lambda self, name="": None
j = run(new_job("EXAMPLE_FILM"))
SH.Transport.entries = _entries
check("filed", j["state"], "done")

print("A disc Riparr ripped itself, back for a re-rip, isn't asked about")
fresh_share("Example Film (1997)")
db.record_disc("fp-EXAMPLE_FILM", kind="movie", title="Example Film (1997)",
               ripped_at=1)
j = run(new_job("EXAMPLE_FILM"))
check("ripped", j["state"], "done")

print("A name somebody confirmed isn't asked about")
fresh_share("Example Film (1997)")
job = new_job("EXAMPLE_FILM")
db.update_job(job["id"], title="Example Film (1997)", confirmed=1)
j = run(db.get_job(job["id"]))
check("ripped", j["state"], "done")

print()
if failures:
    print("%d failed: %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
print("All passed.")
