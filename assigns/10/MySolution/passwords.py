"""Password hashing uses argon2-cffi, never a custom verifier."""

from argon2 import PasswordHasher, Type, extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError


class Passwords:
    def __init__(self, settings):
        self.hasher = PasswordHasher(memory_cost=settings.memory_kib,
                                     time_cost=settings.time_cost,
                                     parallelism=settings.parallelism,
                                     hash_len=32, salt_len=16, type=Type.ID)
        # Unknown users still incur real verification work with the chosen policy.
        self.dummy = self.hasher.hash('dummy verification value; not an account password')

    def hash(self, value):
        return self.hasher.hash(value)

    @staticmethod
    def supported(encoded):
        try:
            if not isinstance(encoded, str) or len(encoded) > 1024:
                return False
            p = extract_parameters(encoded)
            # Bound even stored parameters before allowing a native allocation.
            return (p.type == Type.ID and p.version == 19
                    and 1 <= p.parallelism <= 8 and 8 * p.parallelism <= p.memory_cost <= 262144
                    and 1 <= p.time_cost <= 10 and 8 <= p.salt_len <= 64 and 16 <= p.hash_len <= 64)
        except (InvalidHashError, ValueError, TypeError, OverflowError):
            return False

    def verify(self, encoded, value):
        supported = self.supported(encoded)
        try:
            matched = self.hasher.verify(encoded if supported else self.dummy, value)
            return supported and matched
        except (VerificationError, InvalidHashError, ValueError, TypeError, OverflowError):
            return False

    def needs_upgrade(self, encoded):
        p = extract_parameters(encoded)
        return (p.memory_cost < self.hasher.memory_cost or p.time_cost < self.hasher.time_cost
                or p.parallelism < self.hasher.parallelism or p.hash_len < self.hasher.hash_len
                or p.salt_len < self.hasher.salt_len)

    def upgrade(self, encoded, value):
        p = extract_parameters(encoded)
        # Improve old work factors without lowering any stronger stored setting.
        return PasswordHasher(memory_cost=max(p.memory_cost, self.hasher.memory_cost),
                              time_cost=max(p.time_cost, self.hasher.time_cost),
                              parallelism=max(p.parallelism, self.hasher.parallelism),
                              hash_len=max(p.hash_len, self.hasher.hash_len),
                              salt_len=max(p.salt_len, self.hasher.salt_len), type=Type.ID).hash(value)
