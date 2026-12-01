import binascii
from nacl.signing import SigningKey, VerifyKey
class Signer:
    def __init__(self, seed=None):
        self._k = SigningKey(seed) if seed else SigningKey.generate()
        self.seed = bytes(self._k); self.vk = bytes(self._k.verify_key)
    def hex_seed(self): return binascii.hexlify(self.seed)
    def hex_vk(self): return binascii.hexlify(self.vk)
    def sign(self, msg): return bytes(self._k.sign(msg))
    def signature(self, msg): return self._k.sign(msg).signature
class Verifier:
    def __init__(self, vk_hex): self._v = VerifyKey(binascii.unhexlify(vk_hex))
    def verify(self, msg): return self._v.verify(msg)
