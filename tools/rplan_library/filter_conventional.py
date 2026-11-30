#!/usr/bin/env python3
"""Keep the plans of a screened library that have ordinary room sizes and proportions for a total-area tier (see proportions.py) and whose rooms
all reach the living room directly (no bedroom, bathroom or kitchen behind another private room).
  filter_conventional.py --library screened.json --tier 120 --out lib.json"""
import argparse
import json

import proportions


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--library', required=True)
    ap.add_argument('--tier', required=True, choices=sorted(proportions.TIERS))
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    lib = json.load(open(args.library))
    keep = [p for p in lib['plans'] if p['rplan_conversion']['access'] == 'direct' and proportions.conventional(p, args.tier)]
    lib.update(plan_count=len(keep), conventional_tier=args.tier, plans=keep)
    json.dump(lib, open(args.out, 'w'), ensure_ascii=False)
    print('%d of %d plans are conventional for tier %s (direct access)' % (len(keep), lib['screened_count'], args.tier))


if __name__ == '__main__':
    main()
