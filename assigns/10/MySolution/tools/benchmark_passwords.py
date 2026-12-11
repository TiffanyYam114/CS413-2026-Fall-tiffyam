"""Run from assigns/10: python -B -m MySolution.tools.benchmark_passwords."""

import json
import platform
from statistics import median
from time import perf_counter

from MySolution.auth_policy import AuthSettings
from MySolution.passwords import Passwords


def main():
    settings = AuthSettings.from_env()
    passwords = Passwords(settings)
    # This public benchmark string is not attached to any account or database.
    value = 'benchmark phrase without an account'
    hashing, verification = [], []
    for _ in range(10):
        start = perf_counter()
        encoded = passwords.hash(value)
        hashing.append((perf_counter() - start) * 1000)
        start = perf_counter()
        if not passwords.verify(encoded, value):
            raise RuntimeError('Benchmark verification failed.')
        verification.append((perf_counter() - start) * 1000)
    print(json.dumps({
        'python': platform.python_version(), 'platform': platform.platform(),
        'samples': 10, 'memory_kib': settings.memory_kib,
        'time_cost': settings.time_cost, 'parallelism': settings.parallelism,
        'hash_median_ms': round(median(hashing), 2),
        'verify_median_ms': round(median(verification), 2),
    }, indent=2))


if __name__ == '__main__':
    main()
