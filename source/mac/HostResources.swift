import Foundation
import IOKit
import Metal

struct CPUTicks {
    let user: UInt32
    let system: UInt32
    let idle: UInt32
    let nice: UInt32

    func usage(since old: CPUTicks) -> Double? {
        // Mach exposes independently wrapping 32-bit counters.
        let busy = UInt64(user &- old.user) + UInt64(system &- old.system) + UInt64(nice &- old.nice)
        let total = busy + UInt64(idle &- old.idle)
        return total > 0 ? 100 * Double(busy) / Double(total) : nil
    }
}

// Only the host sampling queue accesses this object and its CPU baseline.
final class HostResourceSampler {
    private let host = mach_host_self()
    private var previous: (ticks: CPUTicks, time: TimeInterval, cores: Int)?

    deinit { mach_port_deallocate(mach_task_self_, host) }

    private func cpuTicks() -> CPUTicks? {
        var info = host_cpu_load_info_data_t()
        let capacity = MemoryLayout.size(ofValue: info) / MemoryLayout<integer_t>.size
        var count = mach_msg_type_number_t(capacity)
        let result = withUnsafeMutablePointer(to: &info) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: capacity) {
                host_statistics(host, HOST_CPU_LOAD_INFO, $0, &count)
            }
        }
        guard result == KERN_SUCCESS, count == capacity else { return nil }
        let t = info.cpu_ticks
        return CPUTicks(user: t.0, system: t.1, idle: t.2, nice: t.3)
    }

    private func cpu() -> [String: Any] {
        let cores = ProcessInfo.processInfo.activeProcessorCount
        guard let ticks = cpuTicks(), cores > 0 else {
            previous = nil
            return ["status": "unavailable"]
        }
        let now = ProcessInfo.processInfo.systemUptime
        defer { previous = (ticks, now, cores) }
        guard let last = previous, last.cores == cores, now > last.time, now - last.time < 12,
              let percent = ticks.usage(since: last.ticks) else {
            return ["status": "warming", "cores": cores]
        }
        return ["status": "ready", "percent": percent, "cores": cores]
    }

    static func usedMemory(internalPages: UInt64, purgeable: UInt64, wired: UInt64, compressed: UInt64,
                           pageSize: UInt64, total: UInt64) -> UInt64? {
        guard pageSize > 0, total > 0 else { return nil }
        let app = internalPages - min(internalPages, purgeable)
        let bytes = (app + wired + compressed) * pageSize
        return bytes <= total ? bytes : nil
    }

    private func memory() -> [String: Any] {
        var info = vm_statistics64_data_t()
        let capacity = MemoryLayout.size(ofValue: info) / MemoryLayout<integer_t>.size
        var count = mach_msg_type_number_t(capacity)
        let result = withUnsafeMutablePointer(to: &info) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: capacity) {
                host_statistics64(host, HOST_VM_INFO64, $0, &count)
            }
        }
        let total = ProcessInfo.processInfo.physicalMemory
        var pageSize: vm_size_t = 0
        guard result == KERN_SUCCESS, host_page_size(host, &pageSize) == KERN_SUCCESS,
              let used = Self.usedMemory(internalPages: UInt64(info.internal_page_count),
                                         purgeable: UInt64(info.purgeable_count), wired: UInt64(info.wire_count),
                                         compressed: UInt64(info.compressor_page_count), pageSize: UInt64(pageSize),
                                         total: total) else {
            return ["status": "unavailable"]
        }
        return ["status": "ready", "usedBytes": used, "totalBytes": total]
    }

    func sample() -> [String: Any] {
        return ["cpu": cpu(), "memory": memory(), "at": Date().timeIntervalSince1970]
    }
}

enum GPUResources {
    private static func number(_ stats: [String: Any], _ keys: [String], upTo limit: Double) -> Double? {
        for key in keys {
            guard let value = stats[key] as? NSNumber, CFGetTypeID(value) != CFBooleanGetTypeID() else { continue }
            let n = value.doubleValue
            if n.isFinite && n >= 0 && n <= limit { return n }
        }
        return nil
    }

    static func measurements(_ stats: [String: Any], unified: Bool?) -> [String: Any] {
        var result: [String: Any] = [:]
        if let percent = number(stats, ["Device Utilization %", "GPU Activity(%)", "Device Utilization % at cur p-state"], upTo: 100) {
            result["percent"] = percent
        }
        let maxBytes = 9_007_199_254_740_991.0
        let system = number(stats, ["In use system memory"], upTo: maxBytes)
        let video = number(stats, ["inUseVidMemoryBytes", "vramUsedBytes"], upTo: maxBytes)
        if let bytes = video, unified != true || system == nil {
            result["memoryBytes"] = bytes
            result["memoryKind"] = unified == true ? "shared" : "video"
        } else if let bytes = system {
            result["memoryBytes"] = bytes
            result["memoryKind"] = unified == false ? "system" : "shared"
        } else if let allocated = number(stats, ["Alloc system memory"], upTo: maxBytes) {
            result["memoryBytes"] = allocated
            result["memoryKind"] = "allocated"
        }
        return result
    }

    private static func read(_ entry: io_registry_entry_t, device: MTLDevice?) -> [String: Any] {
        let property = IORegistryEntryCreateCFProperty(entry, "PerformanceStatistics" as CFString, kCFAllocatorDefault, 0)
        let stats = property?.takeRetainedValue() as? [String: Any] ?? [:]
        return measurements(stats, unified: device?.hasUnifiedMemory)
    }

    private static func modelName(_ entry: io_registry_entry_t) -> String? {
        let value = IORegistryEntryCreateCFProperty(entry, "model" as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue()
        let name = (value as? String) ?? (value as? Data).flatMap { String(data: $0, encoding: .utf8) }
        return name?.trimmingCharacters(in: .whitespacesAndNewlines.union(.controlCharacters))
    }

    static func sample() -> [String: Any] {
        let devices = MTLCopyAllDevices()
        let byID = Dictionary(devices.map { ($0.registryID, $0) }, uniquingKeysWith: { first, _ in first })
        var visited = Set<UInt64>()
        var rows: [[String: Any]] = []

        func collect(_ entry: io_registry_entry_t) {
            var id: UInt64 = 0
            guard IORegistryEntryGetRegistryEntryID(entry, &id) == KERN_SUCCESS, visited.insert(id).inserted else { return }
            let device = byID[id]
            var row = read(entry, device: device)
            guard device != nil || !row.isEmpty else { return }
            row["id"] = String(id)
            row["name"] = device?.name ?? modelName(entry) ?? (IOObjectCopyClass(entry)?.takeRetainedValue() as String? ?? "GPU")
            rows.append(row)
        }

        // Some accelerator drivers publish counters on a different service than Metal's registry entry.
        for driver in ["IOAccelerator", "AGXAccelerator"] {
            var iterator: io_iterator_t = 0
            guard IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching(driver), &iterator) == KERN_SUCCESS else { continue }
            defer { IOObjectRelease(iterator) }
            var entry = IOIteratorNext(iterator)
            while entry != 0 {
                collect(entry)
                IOObjectRelease(entry)
                entry = IOIteratorNext(iterator)
            }
        }
        for device in devices where !visited.contains(device.registryID) {
            let entry = IOServiceGetMatchingService(kIOMainPortDefault, IORegistryEntryIDMatching(device.registryID))
            if entry != 0 {
                collect(entry)
                IOObjectRelease(entry)
            }
        }
        return ["devices": rows.sorted { ($0["id"] as? String ?? "") < ($1["id"] as? String ?? "") },
                "at": Date().timeIntervalSince1970]
    }
}
