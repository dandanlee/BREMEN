import Foundation

@main
enum HardwareReadingsTests {
    static func main() {
        let old = CPUTicks(user: UInt32.max - 4, system: 10, idle: 200, nice: 4)
        let next = CPUTicks(user: 5, system: 14, idle: 280, nice: 10)
        precondition(next.usage(since: old) == 20)
        precondition(old.usage(since: old) == nil)
        precondition(CPUTicks(user: old.user, system: 10, idle: 201, nice: 4).usage(since: old) == 0)
        precondition(HostResourceSampler.usedMemory(internalPages: 6, purgeable: 2, wired: 3,
                                                    compressed: 1, pageSize: 16384, total: 163840) == 131072)
        precondition(HostResourceSampler.usedMemory(internalPages: 5, purgeable: 8, wired: 2,
                                                    compressed: 1, pageSize: 4096, total: 40960) == 12288)

        let idle = GPUResources.measurements(["Device Utilization %": 0, "In use system memory": 2048], unified: true)
        precondition(idle["percent"] as? Double == 0 && idle["memoryKind"] as? String == "shared")
        precondition(idle["memoryBytes"] as? Double == 2048)

        let discrete = GPUResources.measurements(["GPU Activity(%)": 25, "inUseVidMemoryBytes": 800,
                                                 "In use system memory": 200], unified: false)
        precondition(discrete["percent"] as? Double == 25 && discrete["memoryBytes"] as? Double == 800)
        precondition(discrete["memoryKind"] as? String == "video")

        let partial = GPUResources.measurements(["Device Utilization %": -1, "Alloc system memory": 512], unified: true)
        precondition(partial["percent"] == nil && partial["memoryKind"] as? String == "allocated")
        precondition(partial["memoryBytes"] as? Double == 512)
        let onlyPercent = GPUResources.measurements(["Device Utilization %": false, "GPU Activity(%)": 73], unified: nil)
        precondition(onlyPercent["percent"] as? Double == 73 && onlyPercent["memoryBytes"] == nil)
        precondition(GPUResources.measurements(["Device Utilization %": 101], unified: nil).isEmpty)
        print("CPU intervals, RAM accounting and partial GPU counters passed.")
    }
}
