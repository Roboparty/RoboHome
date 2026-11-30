#!/usr/bin/env python3
"""Table of the real-chain trial runs (one experiment per plan, `rplan*` under validation/): kind, status, time, and for failed ones the
stage that failed. Run from the repository root:
  collect_results.py [--validation-dir ../validation-runs] [--batch out/batch1] [--prefix rplan4]"""
import argparse
import glob
import json
import os


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--validation-dir', required=True)
    ap.add_argument('--batch', help='a pick_batch.py output dir; its manifest gives the kind of each plan')
    ap.add_argument('--prefix', default='rplan')
    args = ap.parse_args()
    manifest = json.load(open(os.path.join(args.batch, 'manifest.json'))) if args.batch else {}
    counts = {}
    for exp in sorted(glob.glob(os.path.join(args.validation_dir, args.prefix + '*'))):
        if not os.path.isdir(exp) or not os.path.exists(exp + '/experiment.json'):
            continue
        name = os.path.basename(exp)
        try:
            result = json.load(open(exp + '/results.json'))[0]
        except (OSError, ValueError, IndexError):
            result = None
        if result:
            status = result['status']
            seconds = result.get('elapsed_s')
        else:
            stage = 'build_shell'
            for candidate in ('prepare', 'execute'):
                if os.path.exists('%s/run_01/%s.receipt.json' % (exp, candidate)):
                    stage = candidate
            status, seconds = 'running (%s)' % stage, None
        counts[status] = counts.get(status, 0) + 1
        kind = manifest.get(name.split('_')[-1], {}).get('kind', '')
        print('%-34s %-24s %-52s %s' % (name, kind, status, '' if seconds is None else '%d s' % seconds))
    print(counts)


if __name__ == '__main__':
    main()
