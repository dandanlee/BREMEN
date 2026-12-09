import AppKit
import CoreText
import PDFKit
import Quartz
import UniformTypeIdentifiers
import WebKit

private func artifactError(_ message: String) -> NSError {
    NSError(domain: "Orchestrator.Artifact", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
}

private final class LocalPageNavigation: NSObject, WKNavigationDelegate {
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url?.absoluteString.components(separatedBy:"#").first
        decisionHandler(url == "about:blank" || url == "about:srcdoc" ? .allow : .cancel)
    }
}

final class ArtifactPreview: NSObject, NSWindowDelegate {
    private let window: NSWindow
    private let name: String
    private let data: Data
    private let previewHTML: String?
    private let navigation = LocalPageNavigation()
    private var temporaryDirectory: URL?
    private var quickLook: QLPreviewView?
    private var browser: WKWebView?

    init(name: String, kind: String, data: Data, previewHTML: String? = nil) throws {
        self.previewHTML = previewHTML
        self.name = name
        self.data = data
        window = NSWindow(contentRect:NSRect(x:0,y:0,width:860,height:640),
                          styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        super.init()
        window.isReleasedWhenClosed = false
        window.title = name
        window.minSize = NSSize(width:410,height:330)
        let root = NSStackView()
        root.orientation = .vertical
        root.alignment = .leading
        root.spacing = 0
        window.contentView = root
        let toolbar = NSStackView()
        toolbar.edgeInsets = NSEdgeInsets(top:8,left:14,bottom:8,right:14)
        let filename = NSTextField(labelWithString:name)
        filename.lineBreakMode = .byTruncatingMiddle
        let spacer = NSView()
        let save = NSButton(title:"파일 저장…",target:self,action:#selector(saveFromPreview))
        toolbar.addArrangedSubview(filename)
        toolbar.addArrangedSubview(spacer)
        toolbar.addArrangedSubview(save)
        root.addArrangedSubview(toolbar)
        let content = try makeContent(kind)
        root.addArrangedSubview(content)
        NSLayoutConstraint.activate([toolbar.widthAnchor.constraint(equalTo:root.widthAnchor),
                                     content.widthAnchor.constraint(equalTo:root.widthAnchor)])
        toolbar.setContentHuggingPriority(.required, for:.vertical)
        window.delegate = self
        window.center()
    }

    func show() { window.makeKeyAndOrderFront(nil) }
    func close() { window.close() }

    static func save(name: String, data: Data, in window: NSWindow, completion: @escaping (Result<Bool,Error>)->Void) {
        let panel = NSSavePanel()
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.nameFieldStringValue = name
        panel.prompt = "저장"
        if let type = UTType(filenameExtension:(name as NSString).pathExtension) { panel.allowedContentTypes = [type] }
        panel.beginSheetModal(for:window) { result in
            guard result == .OK, let url = panel.url else { completion(.success(false)); return }
            do { try data.write(to:url,options:.atomic); completion(.success(true)) }
            catch { completion(.failure(error)) }
        }
    }

    @objc private func saveFromPreview() {
        Self.save(name:name,data:data,in:window) { result in
            if case .failure(let error) = result { NSApp.presentError(error) }
        }
    }

    private func makeContent(_ kind: String) throws -> NSView {
        if kind == "pdf" {
            guard let document = PDFDocument(data:data) else { throw artifactError("PDF를 열 수 없습니다.") }
            let reader = PDFView()
            reader.document = document
            reader.autoScales = true
            return reader
        }
        if ["docx","xlsx","pptx"].contains(kind) {
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString,isDirectory:true)
            try FileManager.default.createDirectory(at:dir,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700])
            temporaryDirectory = dir
            let url = dir.appendingPathComponent(name)
            try data.write(to:url,options:.atomic)
            guard let preview = QLPreviewView(frame:.zero,style:.normal) else { throw artifactError("파일 미리보기를 열 수 없습니다.") }
            quickLook = preview
            preview.previewItem = url as NSURL
            return preview
        }
        guard let text = String(data:data,encoding:.utf8) else { throw artifactError("파일 본문을 읽을 수 없습니다.") }
        if kind == "html" || kind == "svg" { return webContent(previewHTML ?? text) }
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = true
        let viewer = NSTextView()
        viewer.isEditable = false
        viewer.isSelectable = true
        viewer.textContainerInset = NSSize(width:18,height:14)
        viewer.autoresizingMask = [.width]
        viewer.font = .monospacedSystemFont(ofSize:13,weight:.regular)
        viewer.string = text
        scroll.documentView = viewer
        return scroll
    }

    // This view is separate from the app UI and has no native message handlers.
    private func webContent(_ html: String) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        let page = WKWebView(frame:.zero,configuration:config)
        browser = page
        page.navigationDelegate = navigation
        let policy = "default-src 'none'; script-src 'unsafe-inline' data:; style-src 'unsafe-inline' data:; img-src data: blob:; font-src data:; media-src data: blob:; frame-src 'none'; connect-src 'none'; object-src 'none'; form-action 'none'; base-uri 'none'"
        let inner = "<!doctype html><meta charset=utf-8><meta http-equiv=\"Content-Security-Policy\" content=\""+policy+"\">"+html
        let attribute = inner.replacingOccurrences(of:"&",with:"&amp;").replacingOccurrences(of:"\"",with:"&quot;")
                             .replacingOccurrences(of:"<",with:"&lt;").replacingOccurrences(of:">",with:"&gt;")
        let outer = "<!doctype html><meta charset=utf-8><style>*{box-sizing:border-box}html,body,iframe{width:100%;height:100%;margin:0;border:0}</style><iframe title=\"아티팩트\" sandbox=\"allow-scripts\" srcdoc=\""+attribute+"\"></iframe>"
        let rules = "[" + ["http","https","ws","wss","ftp","file"].map {
            "{\"trigger\":{\"url-filter\":\"^" + $0 + ":\"},\"action\":{\"type\":\"block\"}}"
        }.joined(separator:",") + "]"
        WKContentRuleListStore.default().compileContentRuleList(forIdentifier:"office-artifact-local-v2",encodedContentRuleList:rules) { [weak page] list,_ in
            guard let page = page else { return }
            guard let list = list else { page.loadHTMLString("미리보기를 준비할 수 없습니다.",baseURL:nil); return }
            page.configuration.userContentController.add(list)
            page.loadHTMLString(outer,baseURL:nil)
        }
        return page
    }

    func windowWillClose(_ notification: Notification) {
        browser?.stopLoading()
        browser?.loadHTMLString("",baseURL:nil)
        quickLook?.previewItem = nil
        if let dir = temporaryDirectory { try? FileManager.default.removeItem(at:dir); temporaryDirectory = nil }
    }
    deinit { if let dir = temporaryDirectory { try? FileManager.default.removeItem(at:dir) } }
}
