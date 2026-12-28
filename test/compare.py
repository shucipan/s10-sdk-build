#!/usr/bin/env python3
"""Compare two clean colcon workspaces. Run through verify.sh in isolation."""
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path
import os
import platform
import re
import resource
import shlex
import shutil
import socket
import subprocess
import tempfile
import time


TESTS = Path(__file__).resolve().parent
SDK = Path('src/S10_sdk_deploy')
DEPLOY = Path('install/s10_sdk_deploy/lib/s10_sdk_deploy/rl_deploy')
RUNNER = SDK/'run_policy/s10_policy_runner.hpp'
GAINS = SDK/'run_policy/s10_gains.cpp'
COMMAND = ('colcon', 'build', '--packages-up-to', 's10_sdk_deploy',
           '--cmake-args', '-DBUILD_PLATFORM=arm')
CXX = 'aarch64-linux-gnu-g++'
EDITS = {
    RUNNER: [('Vec4f(80, 80, 80, 0.)', 'Vec4f(81, 82, 83, 0.)'),
             ('Vec4f(2, 2, 2, 0.8)', 'Vec4f(2.25, 2.5, 2.75, 0.85)')],
    GAINS: [('{80.f, 80.f, 80.f, 0.f}', '{81.f, 82.f, 83.f, 0.f}'),
            ('{2.f, 2.f, 2.f, 0.8f}', '{2.25f, 2.5f, 2.75f, 0.85f}')],
}


def objects(root):
    return {p.relative_to(root): p.stat().st_mtime_ns
            for p in (root/'build').rglob('*.o')}


def build(root, phase):
    print(f'\n== {root.name} {phase} ==', ' '.join(COMMAND), flush=True)
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.monotonic()
    subprocess.run(COMMAND, cwd=root, check=True)
    duration = time.monotonic() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    user = after.ru_utime - before.ru_utime
    sys = after.ru_stime - before.ru_stime
    print(f'wall {duration:.3f}s, user {user:.3f}s, system {sys:.3f}s')
    print('rl_deploy', sha256((root/DEPLOY).read_bytes()).hexdigest())
    return duration



def controls(root):
    # Compile a separate probe *after* both A/B pairs. Use the real target's
    # defines, headers and libraries with the same toolchain and flags.
    directory = root/'build/s10_sdk_deploy'
    target = directory/'CMakeFiles/rl_deploy.dir'
    config = (target/'flags.make').read_text().splitlines()
    flags = [arg for line in config if line.startswith(('CXX_DEFINES =', 'CXX_INCLUDES =',
                                                        'CXX_FLAGS ='))
             for arg in shlex.split(line.split('=', 1)[1])]
    link = shlex.split((target/'link.txt').read_text())
    dest = link.index('-o')
    if link[dest + 1] != 'rl_deploy':
        raise RuntimeError('unexpected link output')
    bindings = list((root/'build').rglob('native_ros.cpp.o'))
    libs = [arg for arg in link[dest + 2:] if not arg.endswith('.o')]
    print('Isolated input tests', root.name, flush=True)
    subprocess.run([CXX, *flags, TESTS/'controls.cpp', '-o', root/'controls',
                    *bindings, *libs], cwd=directory, check=True)
    with_overlay(root, root/'controls')


def schedule(root, begin):
    # mtime marks completion. The actual timer includes configure and install.
    files = (root/'build').rglob('*.o')
    end = {}
    for path in files:
        target = next((p.name[:-4] for p in path.parents if p.name.endswith('.dir')), '')
        key = target if target.startswith('drdds') else target + ':' + path.name
        stamp = (path.stat().st_mtime_ns - begin) / 1e9
        end[key] = max(end.get(key, 0), stamp)
    if root.name == 'modified':
        for item in (root/'build/drdds').rglob('drdds_idl_trees.json'):
            print('Local IDL syntax intermediate, bytes:', item.stat().st_size)
        events = root/'log/latest_build/events.log'
        if events.exists():
            for line in events.read_text(errors='replace').splitlines():
                hit = re.search(r"\[([0-9.]+)\].*?'line': b'.*?((?:Generating |Building |Linking ).*?)\\[nr]", line)
                if hit:
                    print('  start', hit[1], hit[2].split('CMakeFiles/')[-1][-96:])
    print('Last object per group, seconds from A start')
    for name, dt in sorted(end.items(), key=lambda row: row[1]):
        print(f'  {dt:6.3f}  {name}')
    for pkg in ('drdds', 's10_sdk_deploy'):
        log = root/'log/latest_build'/pkg/'stdout.log'
        for line in log.read_text().splitlines():
            if 'Using freshly' in line or 'Configuring done' in line or 'Generating done' in line:
                print(pkg, line)
    for target in ('rl_deploy', 's10_logic', 's10_ros', 'interface'):
        for path in (root/'build').rglob(f'{target}.dir/flags.make'):
            for line in path.read_text().splitlines():
                if line.startswith('CXX_FLAGS'):
                    print(target, line)
                    if not {'-O3', '-DNDEBUG', '-fPIC'} <= set(line.split()):
                        raise RuntimeError(f'Unexpected SDK optimizations for {target}')
                if 'S10_FIXED_CALLBACKS' in line:
                    print(target, *[v for v in line.split() if v.startswith('-DS10_')])


def pair(root, source):
    if any((root/p).exists() for p in ('build', 'install', 'log')):
        raise RuntimeError('workspace must be clean')
    begin = time.time_ns()
    a = build(root, 'A')
    schedule(root, begin)
    old = objects(root)
    shutil.copy2(root/DEPLOY, root/'default_binary')
    if source == GAINS:
        gains, = (root/'build').rglob('s10_gains.cpp.o')
        shutil.copy2(gains, root/'default_gain.o')
    orig = (root/source).read_text()
    edited = orig
    for first, second in EDITS[source]:
        if edited.count(first) != 1:
            raise RuntimeError(f'unexpected gain source: {source}')
        edited = edited.replace(first, second)
    print(''.join(unified_diff(orig.splitlines(True), edited.splitlines(True),
                               str(source), str(source), n=1)))
    (root/source).write_text(edited)
    b = build(root, 'B')
    new = objects(root)
    changed = [f for f, stamp in new.items() if old.get(f) != stamp]
    for p in ('drdds', 's10_sdk_deploy'):
        log = root/'log/latest_build'/p/'stdout.log'
        print('\n'.join(f'{p}: {ln}' for ln in log.read_text().splitlines()
                        if any(w in ln for w in ('Building ', 'Linking ', 'Generating '))))
    print('objects changed:', *(str(p) for p in changed))
    expected = 's10_gains.cpp.o' if source == GAINS else 'main.cpp.o'
    if set(old) != set(new) or [p.name for p in changed] != [expected]:
        raise RuntimeError('unexpected incremental object set')
    if (root/DEPLOY).read_bytes() == (root/'default_binary').read_bytes():
        raise RuntimeError('binary did not change')
    return a, b, orig


def with_overlay(root, *args):
    subprocess.run(['bash', '-ec', 'source install/local_setup.bash && exec "$@"',
                    'validation', *args], check=True, cwd=root)


def trace(root, mode):
    sdk = root/SDK
    ort = sdk/'third_party/onnxruntime/arm'
    gains = []
    if (root/GAINS).exists():
        # Use the exact gain objects built by colcon, including the one from A.
        if mode == 'defaults':
            gains = [root/'default_gain.o']
        else:
            gains = list((root/'build').rglob('s10_gains.cpp.o'))
    out = root/'trace'
    subprocess.run([CXX, '-std=gnu++17', '-O3', '-DNDEBUG', '-fPIC', '-pthread',
                    '-w', '-Irun_policy', '-Iinclude/utils', '-Iinclude/types',
                    '-Ithird_party/eigen', f'-I{ort}/include', TESTS/'policy_trace.cpp',
                    *gains, f'-L{ort}/lib', f'-Wl,-rpath,{ort}/lib', '-lonnxruntime',
                    '-o', out], cwd=sdk, check=True)
    result = subprocess.check_output([out, sdk/'policy/policy.onnx', mode])
    if len(result) != 2 * 152 * 16 * 5 * 4:
        raise RuntimeError('wrong trace length')
    print(root.name, mode, sha256(result).hexdigest())
    return result


def compare(work):
    ref, alt = work/'original', work/'modified'
    for root in (ref, alt):
        shutil.copytree(Path('/input')/root.name/'src', root/'src', symlinks=True)
    a, b, original = pair(ref, RUNNER)
    c, d, modified = pair(alt, GAINS)
    print(f'\nA {a:.3f} -> {c:.3f}s ({c/a:.3%}, target <=20%)')
    print(f'B {b:.3f} -> {d:.3f}s ({d/b:.3%}, target <=10%)')
    with_overlay(alt, 'python3', TESTS/'check_interfaces.py',
                 ref/'install/drdds', alt/'install/drdds')
    for root in (ref, alt):
        controls(root)
        for binary in (root/'default_binary', root/DEPLOY):
            print('isolated idle test', root.name, binary.name)
            with_overlay(root, 'python3', TESTS/'idle_smoke.py', binary)
    results = []
    for mode in ('probe', 'defaults'):
        if mode == 'defaults':
            (ref/RUNNER).write_text(original)
            (alt/GAINS).write_text(modified)
        left, right = (trace(root, mode) for root in (ref, alt))
        if left != right:
            raise RuntimeError(f'{mode}: original and modified traces differ')
        results.append(left)
    if results[0] == results[1]:
        raise RuntimeError('gain edit had no effect')
    print('Correctness: PASS. Both gain sets match; 48,640 float values compared.')
    print('Host timing targets:', 'MET' if c <= .2*a and d <= .1*b else 'NOT MET')
    print('This host is not the S10. On-board acceptance is pending.')


if __name__ == '__main__':
    if platform.machine() != 'aarch64' or {n for _, n in socket.if_nameindex()} != {'lo'}:
        raise SystemExit('Use an isolated ARM64 environment, with loopback only.')
    jobs = len(os.sched_getaffinity(0))
    os.environ.update(CCACHE_DISABLE='1', MAKEFLAGS=f'-j{jobs}',
                      CMAKE_BUILD_PARALLEL_LEVEL=str(jobs), PYTHONDONTWRITEBYTECODE='1')
    print(platform.platform(), 'jobs', jobs, 'ROS', os.environ['ROS_DISTRO'])
    subprocess.run([CXX, '--version'], check=True)
    subprocess.run(['cmake', '--version'], check=True)
    with tempfile.TemporaryDirectory(prefix='s10-') as scratch:
        compare(Path(scratch))
