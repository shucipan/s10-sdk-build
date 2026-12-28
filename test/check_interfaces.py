#!/usr/bin/env python3
"""Check the installed drdds package and exercise every generated binding."""
from collections import Counter
from pathlib import Path
import importlib
import subprocess
import sys

def exported(path):
    out = subprocess.check_output(
        ['nm', '-D', '--defined-only', '--format=posix', str(path)], text=True)
    return Counter(tuple(x.split()[:2]) for x in out.splitlines() if x.strip())


def compare(a, b):
    def installed(prefix):
        return {p.relative_to(prefix) for p in prefix.rglob('*')
                if p.is_file() and p.suffix != '.pyc'}
    left, right = installed(a), installed(b)
    if left != right:
        raise ValueError(f'files only in reference: {left-right}, only in new build: {right-left}')
    dsos = symbols = same = 0
    for path in sorted(left):
        if path.suffix == '.so':
            old, new = exported(a/path), exported(b/path)
            if old != new:
                raise ValueError(f'{path}: missing {list((old-new).items())[:4]}, '
                                 f'unexpected {list((new-old).items())[:4]}')
            dsos += 1
            symbols += sum(old.values())
        elif path.suffix in ('.h', '.hpp', '.py', '.msg', '.srv', '.idl'):
            if (a/path).read_bytes() != (b/path).read_bytes():
                raise ValueError(f'content differs: {path}')
            same += 1
    if not dsos or not symbols or not same:
        raise ValueError('missing installed library, symbol, or source checks')
    print(f'{len(left)} installed files, {same} matching source files, '
          f'{dsos} DSOs, {symbols} matching dynamic symbols')


def bindings(root):
    import drdds.msg
    import drdds.srv
    from rclpy.serialization import serialize_message, deserialize_message
    from rclpy.type_support import check_for_type_support
    if root.resolve() not in Path(drdds.msg.__file__).resolve().parents:
        raise ValueError(f'sourced the wrong drdds: {drdds.msg.__file__}')
    counts = Counter()
    for kind in ('msg', 'srv'):
        ns = importlib.import_module(f'drdds.{kind}')
        for path in sorted((root/'share'/'drdds'/kind).glob(f'*.{kind}')):
            cls = getattr(ns, path.stem)
            check_for_type_support(cls)
            counts[kind] += 1
            for data in ([cls] if kind == 'msg' else [cls.Request, cls.Response]):
                part = data()
                if deserialize_message(serialize_message(part), data) != part:
                    raise ValueError(f'CDR round trip: {data}')
                counts['round_trips'] += 1
    if counts['msg'] < 20 or counts['srv'] < 1:
        raise ValueError(f'incomplete interface set {counts}')
    print(dict(counts))


if __name__ == '__main__':
    original, candidate = (Path(p).resolve() for p in sys.argv[1:])
    compare(original, candidate)
    bindings(candidate)
