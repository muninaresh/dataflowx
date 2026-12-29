"""A file is ready when its size and modification time have not changed for the stable duration, as observed by us.

The observations are a plain dict {name: [size, mtime_ns, unchanged_since]}, so they can be stored in the database."""


def observe(previous, found, now, required_seconds):
    """(new observations, [names that are stable], seconds until the next file could become stable or None)."""
    seen, stable, soonest = {}, [], None
    for name, st in found.items():
        old = (previous or {}).get(name)
        since = old[2] if old and old[0] == st.st_size and old[1] == st.st_mtime_ns else now
        seen[name] = [st.st_size, st.st_mtime_ns, since]
        left = required_seconds - (now - since)
        if left <= 0:
            stable.append(name)
        else:
            soonest = left if soonest is None else min(soonest, left)
    return seen, sorted(stable, key=lambda n: (found[n].st_mtime_ns, n)), soonest
