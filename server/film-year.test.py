#!/usr/bin/env python3
"""A film's year from TMDB, and holding the film when TMDB can't settle the name.

A volume label never carries the year, so a film used to be filed as "Name.mkv" and
the media server guessed which film of that name it was -- and could guess wrong.
`films.decide` is the rule (tested here without a network); the pipeline half runs
the mock drive and share with TMDB's answers stubbed.

Run: python3 server/film-year.test.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

_tmp = tempfile.mkdtemp(prefix="riparr-film-year-test-")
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


def film(title, year, runtime=None, original=None):
    return {"title": title, "original_title": original or title, "year": year,
            "runtime": runtime}


HOUR = 3600
print("The rule")
check("no results: file it as named", films.decide("Example Film", HOUR, []), None)
check("one film of that name, runtime fits: its year",
      films.decide("Example Film", 98 * 60, [film("Example Film", 1997, 98),
                                             film("Example Film Two", 2001, 90)]),
      {"sure": "Example Film (1997)"})
check("spacing and case don't count: TMDB's spelling is used",
      films.decide("Example Film", 98 * 60, [film("ExampleFilm", 1997, 98)]),
      {"sure": "ExampleFilm (1997)"})
check("a leading The doesn't count either",
      films.decide("Example Film", HOUR, [film("The Example Film", 1980)]),
      {"sure": "The Example Film (1980)"})
check("no runtime from TMDB is not a disagreement",
      films.decide("Example Film", 98 * 60, [film("Example Film", 1997)]),
      {"sure": "Example Film (1997)"})
check("a film with no release date is never asserted",
      films.decide("Example Film", HOUR, [film("Example Film", None)]), None)

check("two films of that name, only one the disc's length: that one",
      films.decide("Example Film", 98 * 60, [film("Example Film", 1965, 22),
                                             film("Example Film", 1997, 98)]),
      {"sure": "Example Film (1997)"})
check("a short, a feature and a TV film: the feature",
      films.decide("Example Film", 117 * 60, [film("Example Film", 1996, 119),
                                              film("Example Film", 1981, 7),
                                              film("Example Film", 2022, 40)]),
      {"sure": "Example Film (1996)"})
got = films.decide("Example Film", 98 * 60, [film("Example Film", 1965, 95),
                                             film("Example Film", 1997, 98),
                                             film("Example Film", 2010, 20)])
check("two of that name both the disc's length: ask", "ask" in got, True)
check("suggesting the closer one", got.get("suggest"), "Example Film (1997)")
check("offering all three", got.get("choices"),
      ["Example Film (1965)", "Example Film (1997)", "Example Film (2010)"])
check("and saying how long the disc runs", "98 min" in got.get("ask", ""), True)
got = films.decide("Example Film", 98 * 60, [film("Example Film", 1965, 22),
                                             film("Example Film", 1997)])
check("one with no runtime can't be ruled out: ask", "ask" in got, True)
check("suggesting the one with no runtime", got.get("suggest"), "Example Film (1997)")

got = films.decide("Example Film", 98 * 60, [film("Example Film", 1965, 22)])
check("the only film of that name runs far shorter: ask", "ask" in got, True)
check("still suggesting it", got.get("suggest"), "Example Film (1965)")

got = films.decide("Example Film", HOUR, [film("My Example Film", 1992, 120),
                                          film("Another Film", 2004)])
check("only other names found: ask", "ask" in got, True)
check("keeping the disc's name in the box", got.get("suggest"), "Example Film")
check("offering what was found", got.get("choices"),
      ["My Example Film (1992)", "Another Film (2004)"])
check("a PAL disc 4% fast still fits",
      "sure" in films.decide("Example Film", int(120 * 60 * 0.96),
                             [film("Example Film", 2000, 120)]), True)


print("A year at the end of the label")
_search = films.search
asked = []


def stub_search(table):
    def search(name, key):
        asked.append(name)
        return [dict(c) for c in table.get(name, [])]
    films.search = search


stub_search({"Example Film": [film("Example Film.", 2023, 92), film("Example Film", 1993, 104)]})
check("the year picks the film, searched without it",
      films.lookup("Example Film 2023", 92 * 60, "k"), {"sure": "Example Film. (2023)"})
check("searched for the name alone", asked[-1], "Example Film")
stub_search({"Example Film": [film("Example Film", 2023, 92), film("Example Film", 2023, 30)]})
check("two of that name that year, only one the disc's length: that one",
      films.lookup("Example Film 2023", 92 * 60, "k"), {"sure": "Example Film (2023)"})
stub_search({"Example Film": [film("Example Film", 2023, 40)]})
got = films.lookup("Example Film 2023", 92 * 60, "k")
check("that year's film runs far shorter: ask", "ask" in (got or {}), True)
asked.clear()
stub_search({"Example Film": [film("Example Film", 1982, 117)],
             "Example Film 2049": [film("Example Film 2049", 2017, 164)]})
check("no film of that name that year: the number is part of the title",
      films.lookup("Example Film 2049", 164 * 60, "k"), {"sure": "Example Film 2049 (2017)"})
check("after trying the name alone first", asked, ["Example Film", "Example Film 2049"])
stub_search({"Example Film": [film("Example Film", 1997, 98)]})
check("a name with no trailing year is searched as it is",
      films.lookup("Example Film", 98 * 60, "k"), {"sure": "Example Film (1997)"})
films.search = _search


# ── the pipeline ──

def share_files():
    out = []
    for root, dirs, files in os.walk(SH.MOCK_SHARE_ROOT):
        dirs[:] = [d for d in dirs if d != ".riparr-incoming"]
        out += [os.path.relpath(os.path.join(root, f), SH.MOCK_SHARE_ROOT) for f in files]
    return sorted(out)


def fresh_share():
    shutil.rmtree(SH.MOCK_SHARE_ROOT, ignore_errors=True)
    os.makedirs(os.environ["RIPARR_LIBRARY_MOUNT"], exist_ok=True)
    for row in db.list_shares():
        db.delete_share(row["id"])
    db.conn().execute("DELETE FROM discs")
    db.conn().commit()
    return db.add_share("Media", "nas", "Media", None, None, make_default=True)


ejects = []
P.eject = lambda *a, **k: ejects.append(1) or {"ok": True}
searched = []


def tmdb(results):
    def search(name, key):
        searched.append(name)
        return [dict(r) for r in results]
    films.search = search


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

print("Without a TMDB key nothing changes")
fresh_share()
db.set("transfer_mode", "burst")
db.set("tmdb_api_key", "")
tmdb([film("Example Film", 1997)])
searched.clear()
plain = run(new_job("EXAMPLE_FILM"))
check("filed", plain["state"], "done")
check("under the disc's name", share_files(),
      ["nas/Media/Movies/Example Film/Example Film.mkv"])
check("TMDB not asked", searched, [])

db.set("tmdb_api_key", "k" * 32)
for mode in ("burst", "direct"):
    db.set("transfer_mode", mode)

    print("One film of that name is filed with its year (%s)" % mode)
    fresh_share()
    tmdb([film("Example Film", 1997)])
    sure = run(new_job("EXAMPLE_FILM"))
    check("filed", sure["state"], "done")
    check("with the year", share_files(),
          ["nas/Media/Movies/Example Film (1997)/Example Film (1997).mkv"])

    print("Two films of that name: ripped, then held for a choice (%s)" % mode)
    fresh_share()
    tmdb([film("Example Film", 1965), film("Example Film", 1997)])  # no runtimes
    n = len(ejects)
    held = run(new_job("EXAMPLE_FILM"))
    check("waiting", held["state"], "needs_input")
    check("already ripped", bool(held["local_path"]) and os.path.exists(held["local_path"]),
          True)
    check("the disc came out", len(ejects) > n, True)
    check("the drive is free for the next disc", db.drive_busy(), None)
    check("nothing filed yet", share_files(), [])
    check("the choices kept for the page", db.film_lookup(held).get("choices"),
          ["Example Film (1965)", "Example Film (1997)"])
    ok, _ = rip.answer(held["id"], name="Example Film (1997)")
    check("answered", ok, True)
    j = db.get_job(held["id"])
    check("on its way", j["state"], "transferring")
    rip._send_one(j)
    j = db.get_job(held["id"])
    check("filed", j["state"], "done")
    check("under the chosen name", share_files(),
          ["nas/Media/Movies/Example Film (1997)/Example Film (1997).mkv"])
    check("and remembered for next time", db.get_disc("fp-EXAMPLE_FILM")["title"],
          "Example Film (1997)")

print("A name with a year already is not looked up")
fresh_share()
searched.clear()
db.set("transfer_mode", "burst")
tmdb([film("Example Film", 1965), film("Example Film", 1997)])
job = new_job("EXAMPLE_FILM")
db.update_job(job["id"], title="Example Film (1997)", confirmed=1)
done = run(db.get_job(job["id"]))
check("filed straight away", done["state"], "done")
check("TMDB not asked", searched, [])

print("Skipping a held film discards the rip")
fresh_share()
held = run(new_job("EXAMPLE_FILM"))
check("held", held["state"], "needs_input")
path = held["local_path"]
ok, _ = rip.answer(held["id"], skip=True)
check("skipped", db.get_job(held["id"])["state"], "cancelled")
check("and the rip is gone", os.path.exists(path), False)

print()
if failures:
    print("%d failed: %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
print("All passed.")
