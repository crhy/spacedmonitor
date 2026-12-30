# SPDX-License-Identifier: LicenseRef-rhY-1.0 OR GPL-3.0-or-later
"""Offline transport guards for the never-tested readers in spaced_monitor/nvml.py.

device_uuid, utilization, power_usage, driver_version, pci_link and _shutdown,
plus the _Utilization/_Memory/_MemoryV1/_ProcUtil struct layouts, had no test at
all: tests/test_nvml.py only patches nvml.device_count/nvml.available and drives
collect.py's nvidia_gpu/nvidia_extra. The already-pinned device_count,
device_name, temperature, memory_info, _running_processes and process_utilization
are NOT re-tested here.

These tests drive the ctypes transport itself with a fake libnvidia-ml object and
write through the same byref() pointers the real library receives. The entry
points are plain function attributes because nvml assigns .restype/.argtypes on
each one (a bound class method would reject that with "no attribute restype").
No NVML, no GPU, no gi, no subprocess.
"""

import ctypes
import unittest

from spaced_monitor import nvml

UUID_OK = b"GPU-deadbeef"
DRIVER_OK = b"550.54.14"


# --- fake entry points: they write through byref(out) like the real library ---


def handle_ok(rc=0, seen=None):
    """nvmlDeviceGetHandleByIndex_v2: (index, byref(nvmlDevice_t))."""

    def fn(index, out):
        if seen is not None:
            seen.append(index.value)
        ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p))[0] = 0xDEADBEEF
        return rc

    return fn


def uuid_ok(value=UUID_OK, rc=0, log=None):
    """nvmlDeviceGetUUID: (nvmlDevice_t, char buffer, by-buffer-size)."""

    def fn(dev, buf, size):
        if log is not None:
            log.append((len(buf), size.value))
        buf.value = value
        return rc

    return fn


def util_ok(gpu=42, memory=7, rc=0):
    """nvmlDeviceGetUtilizationRates: (nvmlDevice_t, byref(nvmlUtilization_t))."""

    def fn(dev, out):
        u = ctypes.cast(out, ctypes.POINTER(nvml._Utilization))[0]
        u.gpu = gpu
        u.memory = memory
        return rc

    return fn


def power_ok(milliwatts=150000, rc=0):
    """nvmlDeviceGetPowerUsage: (nvmlDevice_t, byref(unsigned int mW))."""

    def fn(dev, out):
        ctypes.cast(out, ctypes.POINTER(ctypes.c_uint))[0] = milliwatts
        return rc

    return fn


def driver_ok(value=DRIVER_OK, rc=0, log=None):
    """nvmlSystemGetDriverVersion: (char buffer, by-buffer-size). No device."""

    def fn(buf, size):
        if log is not None:
            log.append((len(buf), size.value))
        buf.value = value
        return rc

    return fn


def pci_ok(gen=4, width=16, rc_gen=0, rc_width=0):
    """nvmlDeviceGetCurrPcieLink{Generation,Width}: (nvmlDevice_t, byref(uint))."""

    def generation(dev, out):
        ctypes.cast(out, ctypes.POINTER(ctypes.c_uint))[0] = gen
        return rc_gen

    def link_width(dev, out):
        ctypes.cast(out, ctypes.POINTER(ctypes.c_uint))[0] = width
        return rc_width

    return generation, link_width


def fake_lib(**entry_points):
    """Stand-in for ctypes.CDLL: empty object, plain function attributes."""
    lib = type("FakeNvmlLib", (), {})()
    defaults = {
        "nvmlInit_v2": lambda *args: 0,
        "nvmlShutdown": lambda *args: 0,
        "nvmlDeviceGetHandleByIndex_v2": handle_ok(),
        "nvmlDeviceGetUUID": uuid_ok(),
        "nvmlDeviceGetUtilizationRates": util_ok(),
        "nvmlDeviceGetPowerUsage": power_ok(),
        "nvmlSystemGetDriverVersion": driver_ok(),
        "nvmlDeviceGetCurrPcieLinkGeneration": pci_ok()[0],
        "nvmlDeviceGetCurrPcieLinkWidth": pci_ok()[1],
    }
    for name, fn in defaults.items():
        setattr(lib, name, entry_points.get(name, fn))
    return lib


class Transport(unittest.TestCase):
    """Patch nvml._load / nvml._initialized; restore both in tearDown."""

    def setUp(self):
        self.saved_lib = nvml._lib
        self.saved_initialized = nvml._initialized
        self.saved_load = nvml._load
        nvml._initialized = False
        self.lib = None

    def tearDown(self):
        nvml._lib = self.saved_lib
        nvml._initialized = self.saved_initialized
        nvml._load = self.saved_load

    def given(self, lib):
        """Serve *lib* to the module instead of the real libnvidia-ml."""
        self.lib = lib
        nvml._load = lambda: lib
        return lib

    def no_library(self):
        nvml._load = lambda: None


# --- struct layouts: documented C ABI, pinned so a silent ABI edit cannot pass ---


class TestUtilizationStruct(unittest.TestCase):
    def test_two_uint_percentages_in_order(self):
        fields = nvml._Utilization._fields_
        assert [name for name, _ in fields] == ["gpu", "memory"]
        assert [t for _, t in fields] == [ctypes.c_uint, ctypes.c_uint]
        assert ctypes.sizeof(nvml._Utilization) == 8

    def test_assignments_are_integers(self):
        u = nvml._Utilization()
        u.gpu, u.memory = 42, 7
        assert (u.gpu, u.memory) == (42, 7)


class TestMemoryStructs(unittest.TestCase):
    def test_v2_has_reserved_field(self):
        names = [name for name, _ in nvml._Memory._fields_]
        assert names == ["total", "free", "reserved", "used"]
        types = [t for _, t in nvml._Memory._fields_]
        assert types == [ctypes.c_ulonglong] * 4
        assert ctypes.sizeof(nvml._Memory) == 32

    def test_v1_has_no_reserved_field(self):
        names = [name for name, _ in nvml._MemoryV1._fields_]
        assert names == ["total", "free", "used"]
        assert "reserved" not in names
        assert ctypes.sizeof(nvml._MemoryV1) == 24


class TestProcUtilStruct(unittest.TestCase):
    def test_field_names_and_types(self):
        fields = nvml._ProcUtil._fields_
        assert [name for name, _ in fields] == [
            "pid", "timeStamp", "utilization", "dataBufferSize", "dataBuffer",
        ]
        assert [t for _, t in fields] == [
            ctypes.c_uint, ctypes.c_ulonglong, nvml._Utilization,
            ctypes.c_uint, ctypes.POINTER(ctypes.c_uint),
        ]

    def test_c_abi_offsets_and_padding(self):
        # pid, then padding, then u64 timeStamp (8-byte aligned), then the
        # nested nvmlUtilization_t; the two u32s sit before the 8-byte-aligned
        # pointer, and the struct is padded to 40 bytes.
        assert ctypes.sizeof(nvml._ProcUtil) == 40
        offsets = {name: getattr(nvml._ProcUtil, name).offset
                   for name, _ in nvml._ProcUtil._fields_}
        assert offsets == {"pid": 0, "timeStamp": 8, "utilization": 16,
                           "dataBufferSize": 24, "dataBuffer": 32}

    def test_nested_utilization_is_readable(self):
        s = nvml._ProcUtil()
        s.pid, s.timeStamp = 4242, 1234567890123
        s.utilization.gpu, s.utilization.memory = 42, 7
        assert s.pid == 4242
        assert s.timeStamp == 1234567890123
        assert (s.utilization.gpu, s.utilization.memory) == (42, 7)


# --- success paths: what the pinned readers return and how they call NVML ---


class TestDeviceUuid(Transport):
    def test_uuid_from_buffer_and_index_passed_as_uint(self):
        log = []
        self.given(fake_lib(nvmlDeviceGetUUID=uuid_ok(log=log)))
        assert nvml.device_uuid(2) == "GPU-deadbeef"
        assert log == [(96, 96)]          # buffer and its size agree

    def test_empty_answer_is_none(self):
        self.given(fake_lib(nvmlDeviceGetUUID=uuid_ok(value=b"")))
        assert nvml.device_uuid(0) is None

    def test_entry_point_prototype(self):
        lib = self.given(fake_lib())
        nvml.device_uuid(0)
        fn = lib.nvmlDeviceGetUUID
        assert fn.restype is ctypes.c_int
        assert fn.argtypes == [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint]

    def test_unusable_handle_stops_before_getuuid(self):
        seen = []
        self.given(fake_lib(
            nvmlDeviceGetHandleByIndex_v2=handle_ok(rc=1),
            nvmlDeviceGetUUID=uuid_ok(log=seen),
        ))
        assert nvml.device_uuid(0) is None
        assert seen == []


class TestUtilization(Transport):
    def test_gpu_percent_becomes_float(self):
        self.given(fake_lib(nvmlDeviceGetUtilizationRates=util_ok(gpu=42, memory=7)))
        value = nvml.utilization(0)
        assert value == 42.0
        assert isinstance(value, float) and not isinstance(value, bool)

    def test_zero_is_a_real_answer_not_none(self):
        self.given(fake_lib(nvmlDeviceGetUtilizationRates=util_ok(gpu=0)))
        assert nvml.utilization(0) == 0.0

    def test_entry_point_prototype(self):
        lib = self.given(fake_lib())
        nvml.utilization(1)
        fn = lib.nvmlDeviceGetUtilizationRates
        assert fn.restype is ctypes.c_int
        assert fn.argtypes == [ctypes.c_void_p, ctypes.POINTER(nvml._Utilization)]

    def test_uses_the_pinned_utilization_struct(self):
        self.given(fake_lib(nvmlDeviceGetUtilizationRates=util_ok(gpu=61)))
        assert nvml.utilization(0) == 61.0

class TestPowerUsage(Transport):
    def test_milliwatts_become_watts(self):
        self.given(fake_lib(nvmlDeviceGetPowerUsage=power_ok(milliwatts=150000)))
        value = nvml.power_usage(0)
        assert value == 150.0
        assert isinstance(value, float)

    def test_fractional_watts_survive(self):
        self.given(fake_lib(nvmlDeviceGetPowerUsage=power_ok(milliwatts=1575)))
        assert nvml.power_usage(0) == 1.575

    def test_entry_point_prototype(self):
        lib = self.given(fake_lib())
        nvml.power_usage(0)
        fn = lib.nvmlDeviceGetPowerUsage
        assert fn.restype is ctypes.c_int
        assert fn.argtypes == [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]


class TestDriverVersion(Transport):
    def test_system_version_string(self):
        log = []
        self.given(fake_lib(nvmlSystemGetDriverVersion=driver_ok(log=log)))
        assert nvml.driver_version() == "550.54.14"
        assert log == [(80, 80)]

    def test_empty_answer_is_none(self):
        self.given(fake_lib(nvmlSystemGetDriverVersion=driver_ok(value=b"")))
        assert nvml.driver_version() is None

    def test_entry_point_prototype(self):
        lib = self.given(fake_lib())
        nvml.driver_version()
        fn = lib.nvmlSystemGetDriverVersion
        assert fn.restype is ctypes.c_int
        assert fn.argtypes == [ctypes.c_char_p, ctypes.c_uint]


class TestPciLink(Transport):
    def test_generation_and_width_as_strings(self):
        gen, width = pci_ok(gen=4, width=16)
        self.given(fake_lib(nvmlDeviceGetCurrPcieLinkGeneration=gen,
                            nvmlDeviceGetCurrPcieLinkWidth=width))
        link = nvml.pci_link(0)
        assert link == ("4", "16")
        assert all(isinstance(part, str) for part in link)

    def test_x16_width_of_gen3(self):
        gen, width = pci_ok(gen=3, width=16)
        self.given(fake_lib(nvmlDeviceGetCurrPcieLinkGeneration=gen,
                            nvmlDeviceGetCurrPcieLinkWidth=width))
        assert nvml.pci_link(0) == ("3", "16")

    def test_entry_point_prototypes(self):
        lib = self.given(fake_lib())
        nvml.pci_link(0)
        for name in ("nvmlDeviceGetCurrPcieLinkGeneration",
                     "nvmlDeviceGetCurrPcieLinkWidth"):
            fn = getattr(lib, name)
            assert fn.restype is ctypes.c_int, name
            assert fn.argtypes == [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)], name

    def test_unusable_handle_stops_before_pcie(self):
        self.given(fake_lib(nvmlDeviceGetHandleByIndex_v2=handle_ok(rc=1)))
        assert nvml.pci_link(0) == (None, None)


class TestDeviceHandle(Transport):
    def test_handle_entry_point_prototype(self):
        lib = self.given(fake_lib())
        handle = nvml._device_handle(lib, 3)
        assert handle is not None
        fn = lib.nvmlDeviceGetHandleByIndex_v2
        assert fn.restype is ctypes.c_int
        assert fn.argtypes == [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]

    def test_index_travels_as_unsigned_int(self):
        seen = []
        lib = self.given(fake_lib(nvmlDeviceGetHandleByIndex_v2=handle_ok(seen=seen)))
        nvml._device_handle(lib, 2)
        assert seen == [2]


# --- failure paths: NVML saying "no" is not a crash and not a zero ---


class TestNvmlErrors(Transport):
    def test_getuuid_error(self):
        self.given(fake_lib(nvmlDeviceGetUUID=uuid_ok(rc=1)))
        assert nvml.device_uuid(0) is None

    def test_utilization_error(self):
        self.given(fake_lib(nvmlDeviceGetUtilizationRates=util_ok(gpu=42, rc=3)))
        assert nvml.utilization(0) is None

    def test_power_usage_error(self):
        self.given(fake_lib(nvmlDeviceGetPowerUsage=power_ok(milliwatts=150000, rc=4)))
        assert nvml.power_usage(0) is None

    def test_driver_version_error(self):
        self.given(fake_lib(nvmlSystemGetDriverVersion=driver_ok(rc=5)))
        assert nvml.driver_version() is None

    def test_pci_generation_error(self):
        gen, width = pci_ok(rc_gen=6)
        self.given(fake_lib(nvmlDeviceGetCurrPcieLinkGeneration=gen,
                            nvmlDeviceGetCurrPcieLinkWidth=width))
        assert nvml.pci_link(0) == (None, None)

    def test_pci_width_error(self):
        gen, width = pci_ok(rc_width=7)
        self.given(fake_lib(nvmlDeviceGetCurrPcieLinkGeneration=gen,
                            nvmlDeviceGetCurrPcieLinkWidth=width))
        assert nvml.pci_link(0) == (None, None)

    def test_handle_error_everywhere(self):
        self.given(fake_lib(nvmlDeviceGetHandleByIndex_v2=handle_ok(rc=8)))
        assert nvml.device_uuid(0) is None
        assert nvml.utilization(0) is None
        assert nvml.power_usage(0) is None
        assert nvml.pci_link(0) == (None, None)


class TestNoLibrary(Transport):
    def test_every_pinned_reader_says_none(self):
        self.no_library()
        assert nvml.device_uuid(0) is None
        assert nvml.utilization(0) is None
        assert nvml.power_usage(0) is None
        assert nvml.driver_version() is None
        assert nvml.pci_link(0) == (None, None)

    def test_available_is_false_and_stays_false(self):
        self.no_library()
        assert not nvml.available()
        assert nvml._initialized is False
        assert not nvml.available()


class TestShutdown(Transport):
    def test_shutdown_calls_nvmlshutdown_once(self):
        calls = []
        lib = self.given(fake_lib(
            nvmlShutdown=lambda *args: calls.append("x") or 0))
        nvml._initialized = True
        nvml._shutdown()
        assert calls == ["x"]
        assert nvml._initialized is False

    def test_second_shutdown_is_a_noop(self):
        calls = []
        self.given(fake_lib(nvmlShutdown=lambda *args: calls.append("x") or 0))
        nvml._initialized = True
        nvml._shutdown()
        nvml._shutdown()
        assert calls == ["x"]
        assert nvml._initialized is False

    def test_shutdown_without_init_touches_nothing(self):
        calls = []
        self.given(fake_lib(nvmlShutdown=lambda *args: calls.append("x") or 0))
        nvml._initialized = False
        nvml._shutdown()
        assert calls == []
        assert nvml._initialized is False

    def test_shutdown_resets_state_even_without_library(self):
        self.no_library()
        nvml._initialized = True
        nvml._shutdown()
        assert nvml._initialized is False

    def test_shutdown_pins_nvmlshutdown_prototype(self):
        lib = self.given(fake_lib())
        nvml._initialized = True
        nvml._shutdown()
        assert lib.nvmlShutdown.restype is ctypes.c_int

    def test_init_registers_shutdown_for_process_exit(self):
        registered = []
        real_register = nvml.atexit.register
        nvml.atexit.register = lambda fn, *a: registered.append(fn)
        try:
            self.given(fake_lib())
            assert nvml.available() is True
            assert registered == [nvml._shutdown]
            assert nvml._initialized is True
        finally:
            nvml.atexit.register = real_register


if __name__ == "__main__":
    unittest.main()
