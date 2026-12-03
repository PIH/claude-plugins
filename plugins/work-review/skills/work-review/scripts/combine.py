"""Combine activity counts into an estimated share of time per area, weighted by kind of work.

usage: combine.py MEASURES_JSON

MEASURES_JSON groups measures by kind of work; each measure maps area -> count:
  {"Delivery":               {"Tickets done (assigned)": {"Haiti": 40, ...}, "Commit days": {...}},
   "Review & consulting":    {"Comments on others' tickets": {...}, "PRs reviewed": {...}},
   "Planning & coordination": {"Tickets written for others": {...}, "Docs pages": {...}}}

Method (the same for every role, so coding is not favoured over other work):
  1. Each measure becomes shares that sum to 1 across areas.
  2. A kind's share per area is the plain average of its measures that have data.
  3. The estimated share per area is the plain average of the kinds that have data.
Empty measures and kinds are skipped and listed, so a role without code (product,
data) is not penalised for having no commits, and a developer's many commits count
once as one measure, not once per commit.

Prints JSON: {"kinds": {kind: {area: pct}}, "estimate": {area: pct},
"skipped": [...], "measures_used": {kind: [measure, ...]}}. Percentages are rounded
whole numbers; they estimate effort from activity counts, not hours.
"""
import json
import sys


def shares(counts):
    total = sum(v for v in counts.values() if v > 0)
    return {a: v / total for a, v in counts.items() if v > 0} if total else {}


def average(dicts):
    dicts = [d for d in dicts if d]
    if not dicts:
        return {}
    areas = set().union(*dicts)
    return {a: sum(d.get(a, 0) for d in dicts) / len(dicts) for a in areas}


def combine(measures):
    kinds, skipped, used = {}, [], {}
    for kind, ms in measures.items():
        per_measure = []
        for name, counts in ms.items():
            s = shares(counts or {})
            if s:
                per_measure.append(s)
                used.setdefault(kind, []).append(name)
            else:
                skipped.append(f'{kind} / {name}')
        k = average(per_measure)
        if k:
            kinds[kind] = k
        else:
            skipped.append(kind)
    estimate = average(list(kinds.values()))

    def pct(d):
        return {a: round(100 * v) for a, v in sorted(d.items(), key=lambda x: -x[1])}

    return {'kinds': {k: pct(v) for k, v in kinds.items()}, 'estimate': pct(estimate),
            'skipped': skipped, 'measures_used': used}


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    with open(argv[1]) as f:
        print(json.dumps(combine(json.load(f)), indent=1))


if __name__ == '__main__':
    main(sys.argv)
