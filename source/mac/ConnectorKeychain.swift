import Foundation
import Security

func connectionKey(_ operation: String, _ id: String) -> Int32 {
    guard id.count == 32, id.allSatisfy({ $0.isHexDigit }) else { return 2 }
    let key: [String:Any] = [kSecClass as String:kSecClassGenericPassword,
        kSecAttrService as String:"local.orchestrator.office.data-connection", kSecAttrAccount as String:id]
    switch operation {
    case "set":
        let input = FileHandle.standardInput.readDataToEndOfFile()
        guard !input.isEmpty, input.count <= 128000 else { return 2 }
        var add = key
        add[kSecValueData as String] = input
        add[kSecAttrLabel as String] = "BREMEN 데이터 연결"
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        let result = SecItemAdd(add as CFDictionary,nil)
        return result == errSecSuccess ? 0 : 1
    case "exists":
        var find = key
        find[kSecMatchLimit as String] = kSecMatchLimitOne
        let status = SecItemCopyMatching(find as CFDictionary,nil)
        return status == errSecSuccess ? 0 : (status == errSecItemNotFound ? 3 : 1)
    case "get":
        var find = key
        find[kSecReturnData as String] = true
        find[kSecMatchLimit as String] = kSecMatchLimitOne
        var value: CFTypeRef?
        guard SecItemCopyMatching(find as CFDictionary,&value) == errSecSuccess, let bytes = value as? Data else { return 1 }
        FileHandle.standardOutput.write(bytes)
        return 0
    case "delete":
        let code = SecItemDelete(key as CFDictionary)
        return code == errSecSuccess || code == errSecItemNotFound ? 0 : 1
    default: return 2
    }
}
