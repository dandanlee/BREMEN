import AppKit
import CoreText
import PDFKit

private func artifactError(_ message: String) -> NSError {
    NSError(domain: "Orchestrator.Artifact", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
}

private struct ReportLine {
    let line: CTLine
    let height: CGFloat
    let ascent: CGFloat
}

private let reportLinks = try? NSRegularExpression(pattern:#"\[([^\]\n]+)\]\((https?://[^\s)]+)\)"#)

private func reportLines(_ source: String, width: CGFloat, size: CGFloat, color: NSColor,
                         code: Bool = false) -> [ReportLine] {
    let font = code ? NSFont.monospacedSystemFont(ofSize:size,weight:.regular) :
        (NSFont(name:"ArialUnicodeMS",size:size) ?? NSFont.systemFont(ofSize:size))
    return source.components(separatedBy:"\n").flatMap { value -> [ReportLine] in
        let text = NSMutableAttributedString(string:value,attributes:[.font:font,.foregroundColor:color])
        if !code, let pattern = reportLinks {
            let original = value as NSString
            for match in pattern.matches(in:value,range:NSRange(location:0,length:original.length)).reversed() {
                guard let url = URL(string:original.substring(with:match.range(at:2))) else { continue }
                text.replaceCharacters(in:match.range,with:NSAttributedString(
                    string:original.substring(with:match.range(at:1)),
                    attributes:[.font:font,.link:url,.foregroundColor:NSColor(calibratedRed:0.08,green:0.36,blue:0.47,alpha:1),
                                .underlineStyle:NSUnderlineStyle.single.rawValue]))
            }
        }
        if text.length == 0 { text.append(NSAttributedString(string:" ",attributes:[.font:font])) }
        let setter = CTTypesetterCreateWithAttributedString(text)
        var offset = 0
        var lines: [ReportLine] = []
        while offset < text.length {
            let count = max(1, CTTypesetterSuggestLineBreak(setter,offset,Double(width)))
            let line = CTTypesetterCreateLine(setter,CFRange(location:offset,length:count))
            var ascent: CGFloat = 0, descent: CGFloat = 0
            _ = CTLineGetTypographicBounds(line,&ascent,&descent,nil)
            lines.append(ReportLine(line:line,height:ceil(ascent+descent)+3,ascent:ascent))
            offset += count
        }
        return lines
    }
}

func renderArtifactPDF() throws {
    let input = FileHandle.standardInput.readDataToEndOfFile()
    guard let blocks = try JSONSerialization.jsonObject(with:input) as? [[String:Any]], !blocks.isEmpty else {
        throw artifactError("PDF 본문을 읽을 수 없습니다.")
    }
    let bytes = NSMutableData()
    var page = CGRect(x:0,y:0,width:595.28,height:841.89)
    let margin: CGFloat = 44, top = page.height - 51, bottom: CGFloat = 51
    let width = page.width - 2 * margin
    let ink = NSColor(calibratedRed:0.10,green:0.17,blue:0.20,alpha:1)
    let accent = NSColor(calibratedRed:0.09,green:0.30,blue:0.35,alpha:1)
    guard let sink = CGDataConsumer(data:bytes), let pdf = CGContext(consumer:sink,mediaBox:&page,nil) else {
        throw artifactError("PDF 페이지를 만들 수 없습니다.")
    }
    var number = 0
    var cursor = top
    func nextPage() {
        if number > 0 { pdf.endPDFPage() }
        pdf.beginPDFPage(nil)
        pdf.textMatrix = .identity
        number += 1
        cursor = top
        let footer = NSAttributedString(string:String(number),attributes:[.font:NSFont.systemFont(ofSize:9),.foregroundColor:NSColor.darkGray])
        pdf.textPosition = CGPoint(x:margin+width-10,y:27)
        CTLineDraw(CTLineCreateWithAttributedString(footer),pdf)
    }
    func draw(_ line: ReportLine, x: CGFloat, y: CGFloat) {
        pdf.textPosition = CGPoint(x:x,y:y-line.ascent)
        CTLineDraw(line.line,pdf)
        for run in CTLineGetGlyphRuns(line.line) as! [CTRun] {
            let attrs = CTRunGetAttributes(run) as NSDictionary
            guard let url = attrs[NSAttributedString.Key.link] as? URL else { continue }
            let start = CTRunGetStringRange(run).location
            let offset = CTLineGetOffsetForStringIndex(line.line,start,nil)
            let length = CGFloat(CTRunGetTypographicBounds(run,CFRange(location:0,length:0),nil,nil,nil))
            pdf.setURL(url as CFURL,for:CGRect(x:x+offset,y:y-line.height,width:length,height:line.height))
        }
    }
    nextPage()
    for block in blocks {
        guard let kind = block["kind"] as? String else { throw artifactError("PDF 단락의 종류가 없습니다.") }
        if kind == "table" {
            guard let rows = block["rows"] as? [[String]], let header = rows.first,
                  let columns = rows.map({$0.count}).max(), columns > 0 else { throw artifactError("표의 셀을 읽을 수 없습니다.") }
            // For wide tables, keep the key column at the left of each continuation.
            var groups = [Array(0..<min(6,columns))]
            for start in stride(from:6,to:columns,by:5) { groups.append([0]+Array(start..<min(start+5,columns))) }
            for group in groups {
                let cellWidth = width / CGFloat(group.count)
                func cellLines(_ row: [String], _ heading: Bool) -> [[ReportLine]] {
                    group.map { column in
                        reportLines(column < row.count ? row[column] : "",width:cellWidth-12,size:10,
                                    color:heading ? .white : ink)
                    }
                }
                let headings = cellLines(header,true)
                let lineHeight = (headings.flatMap { $0 }.map { $0.height }.max() ?? 15) + 2
                func paint(_ cells: [[ReportLine]], _ start: Int, _ count: Int, _ heading: Bool, _ stripe: Bool) {
                    let height = CGFloat(count)*lineHeight+8
                    for (column,lines) in cells.enumerated() {
                        let x = margin+CGFloat(column)*cellWidth
                        let rect = CGRect(x:x,y:cursor-height,width:cellWidth,height:height)
                        let fill = heading ? accent : stripe ? NSColor(calibratedWhite:0.96,alpha:1) : .white
                        pdf.setFillColor(fill.cgColor)
                        pdf.fill(rect)
                        pdf.setStrokeColor(NSColor(calibratedWhite:0.83,alpha:1).cgColor)
                        pdf.setLineWidth(0.5)
                        pdf.stroke(rect)
                        for i in lines.indices.dropFirst(start).prefix(count) {
                            draw(lines[i],x:x+6,y:cursor-4-CGFloat(i-start)*lineHeight)
                        }
                    }
                    cursor -= height
                }
                let headCount = headings.map { $0.count }.max() ?? 1
                let headHeight = CGFloat(headCount)*lineHeight+8
                let canRepeatHeader = headHeight < (top-bottom)/2
                if cursor < top && cursor-bottom < min(top-bottom,headHeight+lineHeight+8) { nextPage() }
                for (index,row) in rows.enumerated() {
                    let cells = index == 0 ? headings : cellLines(row,false)
                    let total = cells.map { $0.count }.max() ?? 1
                    var start = 0
                    let rowHeight = CGFloat(total)*lineHeight+8
                    if index > 0 && rowHeight <= top-bottom-headHeight && rowHeight > cursor-bottom {
                        nextPage()
                        if canRepeatHeader { paint(headings,0,headCount,true,false) }
                    }
                    while start < total {
                        let room = Int(floor((cursor-bottom-8)/lineHeight))
                        if room <= 0 {
                            nextPage()
                            if index > 0 && canRepeatHeader { paint(headings,0,headCount,true,false) }
                            continue
                        }
                        let count = min(total-start,room)
                        paint(cells,start,count,index==0,!index.isMultiple(of:2))
                        start += count
                    }
                }
                cursor -= 12
            }
            continue
        }
        guard let text = block["text"] as? String else { throw artifactError("PDF 단락을 읽을 수 없습니다.") }
        let heading = kind.hasPrefix("h")
        let size: CGFloat = ["h1":24,"h2":17,"h3":14,"code":10][kind] ?? 11.5
        let indent: CGFloat = kind == "li" || kind == "code" ? 12 : 0
        let lines = reportLines(text,width:width-indent,size:size,color:heading ? accent : ink,code:kind=="code")
        if heading && cursor < top && cursor-bottom < min(top-bottom,lines.reduce(22){$0+$1.height}) { nextPage() }
        for line in lines {
            if cursor-bottom < line.height { nextPage() }
            draw(line,x:margin+indent,y:cursor)
            cursor -= line.height
        }
        cursor -= heading ? 9 : 7
    }
    pdf.endPDFPage()
    pdf.closePDF()
    guard let provider = CGDataProvider(data:bytes as CFData), let document = CGPDFDocument(provider),
          document.numberOfPages == number else {
        throw artifactError("완성된 PDF의 페이지를 다시 읽을 수 없습니다.")
    }
    let check = try JSONSerialization.data(withJSONObject:["pageCount":number,"packageReadable":true])
    FileHandle.standardError.write(Data("BREMEN_PDF_CHECKS ".utf8) + check + Data([10]))
    try FileHandle.standardOutput.write(contentsOf:bytes as Data)
}

private func printPDFText(_ path: String) -> Never {
    func rejectPDF(_ message: String) -> Never {
        FileHandle.standardError.write(Data(message.utf8))
        exit(2)
    }
    let url = URL(fileURLWithPath: path)
    guard let doc = PDFDocument(url: url), !doc.isLocked else { rejectPDF("PDF를 열 수 없습니다. 암호 설정을 확인해 주세요.") }
    guard doc.pageCount <= 600 else { rejectPDF("PDF는 한 번에 600쪽까지 읽을 수 있습니다.") }
    var pages: [String] = [], size = 0
    for i in 0..<doc.pageCount {
        let page = doc.page(at: i)?.string ?? ""
        size += page.utf8.count
        guard size <= 100000 else { rejectPDF("추출된 PDF 본문이 100,000바이트를 넘습니다. 필요한 쪽을 나누어 첨부해 주세요.") }
        pages.append(page)
    }
    guard let output = try? JSONEncoder().encode(pages) else { rejectPDF("PDF 본문을 변환하지 못했습니다.") }
    FileHandle.standardOutput.write(output)
    exit(0)
}
let args = CommandLine.arguments
if args.count == 2 && args[1] == "--render-pdf" {
    do { try renderArtifactPDF(); exit(0) }
    catch { FileHandle.standardError.write(Data(error.localizedDescription.utf8)); exit(1) }
}
if args.count == 3 && args[1] == "--pdf-text" { printPDFText(args[2]) }
exit(2)
