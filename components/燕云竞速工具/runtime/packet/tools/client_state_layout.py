"""Pure exact-build layout helpers; caller owns bounded reads and cleanup."""
import struct


def u64(data, offset=0):
    return struct.unpack_from('<Q', data, offset)[0]


def u32(data, offset=0):
    return struct.unpack_from('<I', data, offset)[0]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def lua_registry(read, base, profile):
    offsets = profile['offsets']
    layout = profile.get('luaRootLayout', 'inline-state-pointer')
    if layout == 'inline-state-pointer':
        root = read(base + int(offsets['luaRootRva'], 16), 16, 'Exact legacy inline Lua root')
        state = read(u64(root, 8), 64, 'Legacy Lua state')
        global_state = read(u64(state, 32), 112, 'Legacy Lua global state')
        require(global_state[72] == 0x45, 'Legacy registry tag differs')
        return u64(global_state, 64), u32(global_state, 96), None
    require(layout == 'first-state-allocation', 'Unsupported Lua root layout')
    allocation = u64(read(base + int(offsets['luaAllocationSlotRva'], 16), 8, 'Exact first-state allocation slot'))
    block = read(allocation, 0x200, 'Exact constructor-based Lua allocation header')
    image_size = int(profile['imageSize'], 16)
    require(block[16] == 8 and u64(block, 0x28) == allocation + 0xe0
            and u64(block, 0x1e8) == allocation + 8 and block[0x128] == 0x45
            and base <= u64(block, 0xe0) < base + image_size,
            'Constructor-based Lua root invariants differ')
    return u64(block, 0x120), u32(block, 0x140), allocation


def asio_header(read, address, profile):
    obj = read(address, 80, 'Exact Asio native bridge header')
    expected = profile.get('asioNativeType', 19)
    require(obj[8] == 12 and u64(obj, 48) >= 16
            and struct.unpack_from('<H', obj, 64)[0] == expected,
            'Asio native type or storage differs')
    if profile.get('luaRootLayout') != 'first-state-allocation':
        return obj
    require(expected == 21 and obj[24] == 0x4b and obj[40] == 0x5a and u64(obj, 48) == 24,
            'New Asio class/dictionary/storage layout differs')
    klass, seen, classes = u64(obj, 16), set(), []
    for _ in range(8):
        require(klass not in seen, 'Cyclic Asio class chain')
        seen.add(klass)
        header = read(klass, 72, 'Exact Asio class metadata')
        require(header[8] == 11 and header[32] == 0x44, 'Invalid Asio class metadata')
        name_address = u64(header, 24)
        text = read(name_address, 32, 'Exact Asio class-name header')
        require(text[8] == 4 and 0 < text[17] <= 64, 'Invalid Asio class-name length')
        name = read(name_address + 32, text[17], 'Exact Asio class-name string').decode('ascii')
        storage = u32(read(klass + 0x274, 4, 'Exact Asio class storage-size metadata'))
        classes.append({'name': name, 'classStorageBytes': storage})
        if header[48] == 0:
            break
        require(header[48] == 0x4b, 'Invalid Asio base-class tag')
        klass = u64(header, 40)
    else:
        raise ValueError('Asio class depth limit')
    require(classes == profile['asioClassChain'], 'Exact build Asio class chain differs')
    require(read(address, 80, 'Recheck Asio header') == obj, 'Asio object changed')
    return obj


def vtable_entries(read, base, profile):
    for guard in profile.get('vtableGuards', []):
        expected = tuple(base + int(rva, 16) for rva in guard['entries'])
        data = read(base + int(guard['rva'], 16), len(expected) * 8, 'Exact build vtable entries')
        require(struct.unpack('<' + 'Q' * len(expected), data) == expected, 'Exact build vtable entries differ')


def recheck_connection(read, base, profile, allocation, impl_address, transform_address, wrapper_address, wrapper):
    if allocation is None:
        return
    require(u64(read(impl_address + 0x50, 8, 'Recheck connection transform')) == transform_address
            and u64(read(transform_address + 0x10, 8, 'Recheck inbound wrapper')) == wrapper_address
            and read(wrapper_address, 16, 'Recheck inbound wrapper identity') == wrapper
            and u64(read(base + int(profile['offsets']['luaAllocationSlotRva'], 16), 8,
                         'Recheck first-state allocation slot')) == allocation,
            'Connection or Lua allocation changed during read')
