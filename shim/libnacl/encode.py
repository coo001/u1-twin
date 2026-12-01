import binascii
def hex_encode(data): return binascii.hexlify(data)
def hex_decode(data): return binascii.unhexlify(data)
