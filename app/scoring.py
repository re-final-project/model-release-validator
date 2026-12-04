import numpy as np

def score(y, baseline, candidate, policy):
    y, baseline, candidate = map(np.asarray, (y, baseline, candidate))
    if not len(y) or y.shape != baseline.shape or y.shape != candidate.shape or not all(np.isfinite(v).all() for v in (y, baseline, candidate)):
        raise ValueError('empty, mismatched or non-finite predictions')
    be, ce = abs(y - baseline), abs(y - candidate)
    checks, reasons = [], []
    def check(name, passed, **details):
        checks.append(dict(name=name, passed=bool(passed), **details))
        if not passed:
            reasons.append(name)
    check('overall_mae', ce.mean() <= be.mean() + policy['overall_tolerance'], baseline=float(be.mean()), candidate=float(ce.mean()))
    groups = []
    for lo, hi in policy['age_bins']:
        mask = (y >= lo) & (y < hi)
        n = int(mask.sum())
        b, c = (float(be[mask].mean()), float(ce[mask].mean())) if n else (None, None)
        groups.append(dict(lower=lo, upper=hi, count=n, baseline_mae=b, candidate_mae=c))
        check(f'sample_count:{lo}-{hi}', n >= policy['min_samples'], count=n)
        check(f'group_mae:{lo}-{hi}', n > 0 and c <= b + policy['group_tolerance'], baseline=b, candidate=c)
    check('age_coverage', sum(g['count'] for g in groups) == len(y))
    return dict(passed=not reasons, blocking_reasons=reasons, checks=checks, groups=groups, count=len(y), baseline_mae=float(be.mean()), candidate_mae=float(ce.mean()))
