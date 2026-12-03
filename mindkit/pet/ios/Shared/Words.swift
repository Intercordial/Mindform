// The words of the faces, as the Mac app and the page say them.

import Foundation

enum Words {
    static let status = ["idle": "空闲", "awake": "醒着", "dreaming": "在做梦", "birth": "正在诞生", "offline": "离线", "unwell": "想不了事情"]

    /// "刚才", "3 分钟前", "2 小时前", "昨天 21:40", "12月1日".
    static func ago(_ date: Date, now: Date = Date()) -> String {
        let s = now.timeIntervalSince(date)
        if s < 60 { return "刚才" }
        if s < 3600 { return "\(Int(s / 60)) 分钟前" }
        if s < 6 * 3600 { return "\(Int(s / 3600)) 小时前" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "zh_CN")
        f.dateFormat = Calendar.current.isDateInToday(date) ? "HH:mm" : Calendar.current.isDateInYesterday(date) ? "昨天 HH:mm" : "M月d日 HH:mm"
        return f.string(from: date)
    }

    static func time(_ date: Date) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "zh_CN")
        f.dateFormat = Calendar.current.isDateInToday(date) ? "HH:mm" : "M月d日 HH:mm"
        return f.string(from: date)
    }
}
