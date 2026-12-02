// Mindform Pet: the Mindform on the macOS desktop. An accessory app (no Dock icon): the pet, and an item in the
// menu bar. See README.md.

import AppKit

let app = NSApplication.shared
let controller = Controller()
app.delegate = controller
app.setActivationPolicy(.accessory)
app.run()
