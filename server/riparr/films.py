"""Films: the year a disc's film came out, from TMDB, and when to ask instead.

A film's volume label carries its name and never its year, so the file used to be
named "Mouse Hunt.mkv" and Jellyfin had to guess which Mouse Hunt -- it picked the 1965
one for a disc of the 1997 film. With a TMDB key Riparr looks the name up, and the rule
is the one the rest of the box keeps: assert only what is certain, and ask otherwise.

* **Sure:** exactly one film of this name fits the disc's runtime. The year is used,
  with TMDB's spelling of the title. Several films may share the name -- TMDB lists
  shorts beside features, so a 7-minute and a 40-minute film called the same as a
  two-hour one are common -- and when only one of them is the disc's length, that one
  is the film -- provided its runtime is known. A film TMDB gives no runtime for can
  be neither ruled out nor picked this way.
* **Ask:** more than one film of the name fits, the only one with the name runs a
  different length from the disc, or the search found films with other names only
  ("Cousin Vinny" finds "My Cousin Vinny"). The film is ripped and then held, with the
  candidates offered.
* **Nothing:** no key, no answer, no results. The film is named from the disc, as before.

`decide` is pure, so the rules are tested without a network; `lookup` is the only part
that asks TMDB. Never raises: a lookup that fails is the "nothing" case.
"""
import logging
import re
import urllib.parse

from . import tv

log = logging.getLogger("riparr.films")

# How far a disc's main title may run from TMDB's runtime and still be the same film.
# TMDB rounds to the minute and counts the credits; a PAL disc runs 4% fast; a
# director's cut adds minutes. Fifteen minutes or an eighth, whichever is more, takes
# all of that, while a 1965 short and a 1997 feature stay far apart.
RUNTIME_SLACK_SECONDS = 15 * 60
RUNTIME_SLACK_SHARE = 0.125

MAX_CHOICES = 4          # films offered when Riparr has to ask
MAX_DETAILS = 5          # runtimes looked up, one request each, for same-named films


def _key(title):
    """A title reduced to what tells films apart: letters and digits, "and" for "&", no
    leading "the". "MouseHunt" and "Mouse Hunt" are the same key; so are "The Birdcage"
    and "Birdcage"."""
    t = (title or "").lower().replace("&", " and ")
    t = re.sub(r"^\s*the\s+", "", t)
    return re.sub(r"[\W_]+", "", t)


def _runtime_fits(disc_seconds, minutes):
    if not disc_seconds or not minutes:
        return True                       # nothing to compare is not a disagreement
    slack = max(RUNTIME_SLACK_SECONDS, RUNTIME_SLACK_SHARE * minutes * 60)
    return abs(disc_seconds - minutes * 60) <= slack


def label(c):
    """How a candidate is written in a file name and in the name box: "Title (Year)"."""
    return "%s (%s)" % (c["title"], c["year"]) if c.get("year") else c["title"]


def _note(c):
    parts = [str(c["year"])] if c.get("year") else []
    if c.get("runtime"):
        parts.append("%d min" % c["runtime"])
    return "%s (%s)" % (c["title"], ", ".join(parts)) if parts else c["title"]


def decide(name, disc_seconds, candidates):
    """What to do about a film's name, given TMDB's candidates for it.

    `candidates` are TMDB's search results in its order, each {"title", "year",
    "runtime" (minutes or None), "original_title"}. Returns None (file it as named),
    {"sure": "Title (Year)"} or {"ask": question, "suggest": name for the box,
    "choices": ["Title (Year)", ...]}.
    """
    want = _key(name)
    if not want or not candidates:
        return None
    dated = [c for c in candidates if c.get("year")]
    same = [c for c in dated
            if want in (_key(c.get("title")), _key(c.get("original_title")))]
    disc_min = int(round(disc_seconds / 60.0)) if disc_seconds else None
    if len(same) == 1:
        only = same[0]
        if _runtime_fits(disc_seconds, only.get("runtime")):
            return {"sure": label(only)}
        return {
            "ask": ("TMDB's only film called %s is %s, but this disc's film runs %d "
                    "min. Check the name, then file it." % (name, _note(only), disc_min)),
            "suggest": label(only), "choices": [label(only)]}
    if len(same) > 1:
        fits = [c for c in same if _runtime_fits(disc_seconds, c.get("runtime"))]
        # Picked only on a runtime that was actually compared: a film TMDB gives no
        # runtime for is never ruled out, and never proved either.
        if len(fits) == 1 and disc_seconds and fits[0].get("runtime"):
            return {"sure": label(fits[0])}
        best = min(fits or same, key=lambda c: abs((c.get("runtime") or 0) * 60
                                                   - (disc_seconds or 0)))
        shown = same[:MAX_CHOICES]
        if best not in shown:
            shown = [best] + shown[:MAX_CHOICES - 1]
        runs = " This disc's film runs %d min." % disc_min if disc_min else ""
        return {
            "ask": ("%d films are called %s: %s.%s Pick one, then file it."
                    % (len(same), name, "; ".join(_note(c) for c in shown), runs)),
            "suggest": label(best), "choices": [label(c) for c in shown]}
    near = dated[:MAX_CHOICES]
    if not near:
        return None
    return {
        "ask": ("No film is called exactly %s. The closest are %s. Pick one or type "
                "the name, then file it." % (name, "; ".join(_note(c) for c in near))),
        "suggest": name, "choices": [label(c) for c in near]}


def _year(date):
    m = re.match(r"(\d{4})", date or "")
    return int(m.group(1)) if m else None


def search(name, key):
    """TMDB's films for a name, as `decide` takes them. [] when it can't be asked."""
    if not key or not name:
        return []
    try:
        got = tv._tmdb_get("/search/movie?" + urllib.parse.urlencode(
            {"query": name, "include_adult": "false"}), key)
    except Exception as e:
        log.info("TMDB film search for %r failed: %s", name, e)
        return []
    out = [{"id": r.get("id"), "title": r.get("title") or "",
            "original_title": r.get("original_title") or "",
            "year": _year(r.get("release_date")), "runtime": None}
           for r in got.get("results") or [] if r.get("title")]
    # Runtimes only for the films that share the name: they are the ones the decision
    # turns on, and each costs a request.
    want = _key(name)
    for c in [c for c in out if want in (_key(c["title"]), _key(c["original_title"]))
              ][:MAX_DETAILS]:
        try:
            c["runtime"] = tv._tmdb_get("/movie/%d" % int(c["id"]), key).get("runtime") \
                or None
        except Exception as e:
            log.info("TMDB runtime for film %s failed: %s", c["id"], e)
    return out


# A year at the end of a label: THE_SUPER_MARIO_BROS_MOVIE_2023. It is usually the
# film's year, and searched for as part of the name it matched no title at all, so the
# film was filed as "... Movie 2023" with no year. It can also be part of the title
# (BLADE_RUNNER_2049), which is why it is only ever a hint: see `decide_year`.
TRAILING_YEAR = re.compile(r"^(.*\S)\s+((?:19|20)\d{2})$")


def decide_year(name, year, disc_seconds, candidates):
    """`decide` for a name whose label ended in `year`: only the films of that name
    released that year count. None when none was, so the caller can try the label's
    words as the whole title instead."""
    want = _key(name)
    same = [c for c in candidates if c.get("year") == year
            and want in (_key(c.get("title")), _key(c.get("original_title")))]
    if not same:
        return None
    return decide(name, disc_seconds, same)


# ── the library: is this film already there? ──
#
# Riparr knows a disc it ripped by its fingerprint. A film that reached the library some
# other way -- ripped years ago with other tools, copied off an old drive -- has no
# fingerprint, and the disc for it gets ripped again. The only thing the two share is
# the name, so the library's folder names are compared with the film's, the same way
# `_key` compares TMDB's spellings with the disc's.

_VIDEO_EXT = re.compile(r"\.(mkv|mp4|m4v|avi|iso|ts|m2ts|wmv|mov|mpg|mpeg)$", re.I)
_TAGS = re.compile(r"\s*[\[{][^\]}]*[\]}]")          # [tmdbid-123], {edition-...}
_PAREN_YEAR = re.compile(r"^(.*\S)\s*\(((?:19|20)\d{2})\)$")


def _entry(name):
    """(key, year) for a library entry or a film name: "Mouse Hunt (1997)" and the
    folder "MouseHunt (1997) [tmdbid-123]" both come out as ("mousehunt", 1997); a file
    left loose in the folder is read without its extension."""
    n = _TAGS.sub("", _VIDEO_EXT.sub("", (name or "").strip())).strip()
    m = _PAREN_YEAR.match(n)
    return (_key(m.group(1)), int(m.group(2))) if m else (_key(n), None)


def in_library(names, entries):
    """The library entry that is this film, or None.

    `names` are what the film might be called -- the name off the disc and TMDB's for
    it -- and `entries` the names in the library's film folder. The titles must match as
    `_key` reads them. A year on both sides must agree, so two films of one name stay
    apart; a year on only one side is no disagreement, since a third of an older library
    has none. An entry whose year matches is preferred to one with no year.
    """
    entries = [e for e in entries or [] if e and not e.startswith(".")]
    wanted = []
    for name in names or []:
        key, year = _entry(name)
        if not key:
            continue
        wanted.append((key, year))
        m = TRAILING_YEAR.match((name or "").strip())
        if m and year is None:            # a label's bare year: "EXAMPLE_FILM_2023"
            wanted.append((_key(m.group(1)), int(m.group(2))))
    best = None
    for e in entries:
        ekey, eyear = _entry(e)
        for key, year in wanted:
            if ekey != key or (year and eyear and year != eyear):
                continue
            if year and eyear == year:
                return e
            best = best or e
    return best


def lookup(name, disc_seconds, key):
    """`decide` on TMDB's answer for this name. None when there is nothing to say."""
    try:
        m = TRAILING_YEAR.match((name or "").strip())
        if m:
            got = decide_year(m.group(1), int(m.group(2)), disc_seconds,
                              search(m.group(1), key))
            if got:
                return got
        return decide(name, disc_seconds, search(name, key))
    except Exception as e:                 # a helper, never a reason to lose a film
        log.warning("Film lookup for %r failed: %s", name, e)
        return None
