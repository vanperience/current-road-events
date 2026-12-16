"""Conservative finite DATEX II 2.3 periods; None means unresolved, never clear."""

NS = '{http://datex2.eu/schema/2/2_0}'
MAX_WINDOWS = 32


def _time(parent, name, parse_time):
    nodes = parent.findall(NS + name)
    if len(nodes) != 1 or len(nodes[0]) or nodes[0].attrib:
        return None
    result = parse_time((nodes[0].text or '').strip())
    return result if result > 0 else None


def _period(node, parse_time):
    if node.attrib or (node.text or '').strip() or any((child.tail or '').strip() for child in node):
        return None
    for child in node:
        if child.tag in (NS + 'startOfPeriod', NS + 'endOfPeriod'):
            continue
        # DATEX 2.3 DayWeekMonth: omitted day/week/month imposes no filter.
        if (child.tag == NS + 'recurringDayWeekMonthPeriod' and not len(child)
                and not child.attrib and not (child.text or '').strip()):
            continue
        return None
    start = _time(node, 'startOfPeriod', parse_time)
    end = _time(node, 'endOfPeriod', parse_time)
    return (start, end) if start and end and start < end else None


def _merge(windows):
    merged = []
    for start, end in sorted(windows):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def finite_windows(spec, parse_time):
    """Return bounded, disjoint [start,end) pieces, or None for any uncertainty."""
    if (spec.tag != NS + 'validityTimeSpecification' or spec.attrib
            or (spec.text or '').strip() or any((child.tail or '').strip() for child in spec)):
        return None
    allowed = {NS + name for name in ('overallStartTime', 'overallEndTime', 'validPeriod', 'exceptionPeriod')}
    if any(child.tag not in allowed for child in spec):
        return None
    outer_start = _time(spec, 'overallStartTime', parse_time)
    outer_end = _time(spec, 'overallEndTime', parse_time)
    if not outer_start or not outer_end or outer_start >= outer_end:
        return None
    valid = spec.findall(NS + 'validPeriod')
    excluded = spec.findall(NS + 'exceptionPeriod')
    if len(valid) + len(excluded) > MAX_WINDOWS:
        return None
    ranges = []
    for collection in (valid, excluded):
        clipped = []
        for node in collection:
            period = _period(node, parse_time)
            if period is None:
                return None
            start, end = max(outer_start, period[0]), min(outer_end, period[1])
            if start < end:
                clipped.append((start, end))
        ranges.append(_merge(clipped))
    windows = ranges[0] if valid else [(outer_start, outer_end)]
    result = []
    for start, end in windows:
        for cut_start, cut_end in ranges[1]:
            if cut_end <= start or cut_start >= end:
                continue
            if start < cut_start:
                result.append((start, cut_start))
            start = max(start, cut_end)
            if start >= end:
                break
        if start < end:
            result.append((start, end))
    return result if len(result) <= MAX_WINDOWS else None
