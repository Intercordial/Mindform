# Mindform desktop pet

A small transparent, frameless, always-on-top window with one of the house's
minds in Xirang. It loads the pet page of the owner's window (the house's
Gateway, which `mindform up` serves on port 8770):
`<window>/pet.html?agent=sora`. The page speaks the same viewer protocol as the
window's main page, so both show the same mind at the same moment: status
(sleeping, thinking, speaking, working), speech bubbles, her voice with lip
sync, push-to-talk and "让她看看" (show her your camera or screen). The pet
shows her while she is in the plot the window is focused on; when she is in
another plot it says so ("不在这里 · 在 (i,j)"). What you say through the pet
is said, as you, in that plot (as the window's page does).

Only three files matter: `package.json`, `main.js`, `preload.js`. Everything
you see comes from the Gateway, so updating the web page needs no pet update.

## Run it on a Mac

1. Install Node.js (version 20 or newer), for example with Homebrew:

   ```sh
   brew install node
   ```

2. Forward the owner's window's port from the machine that runs Mindform, and
   keep this terminal open (`-N`: no remote shell, just the tunnel):

   ```sh
   ssh -N -L 8770:localhost:8770 <server>
   ```

   Check it in a browser: <http://localhost:8770/> should show the window
   (Sora's house and the plots around it).

3. Get the `pet/` folder onto the Mac (clone the repository or copy the
   folder), then:

   ```sh
   cd pet
   npm install
   npm start
   ```

   The first `npm start` downloads the Electron runtime (about 100 MB) once.

Settings (environment variables):

| variable | default | meaning |
|---|---|---|
| `MINDFORM_URL` | `http://localhost:8770` | the owner's window (Gateway) address: `https://...`, or `http://` only to this machine (the SSH tunnel) |
| `MINDFORM_AGENT` | `sora` | which character (`sora`, `yui`, `nana`) |
| `MINDFORM_TOKEN` | (none) | access token, only when the Gateway listens beyond localhost; it can also be given as `MINDFORM_URL=https://host/?token=...` |

The pet refuses plain `http://` to another machine: your speech, camera and
screen frames and the token would cross the network unencrypted. Use the SSH
tunnel (the default) or an https address.

For example `MINDFORM_AGENT=yui npm start`.

## Using it

- **Move** it by dragging the character; **resize** it from the window edges.
  The position and size are remembered
  (`~/Library/Application Support/mindform-pet/window-state.json`).
- **Menu**: right-click anywhere, the `…` button, or the tray icon in the menu
  bar: 总在最前 (always on top), 在浏览器中打开窗口 (open the owner's window in
  the browser), 重新载入 (reload), 退出 (quit).
- **Buttons** (left to right):
  - microphone: hold to talk, release to send (speech recognition runs in the
    page with a short-lived token from the Gateway; the Azure key never leaves
    the server);
  - hands-free: keeps listening and sends each sentence; phrases heard while
    she is speaking are dropped, so her own voice from the speakers is not sent
    back;
  - speaker: her voice on or off (the pet remembers this choice);
  - eye, "让她看看": send her one frame from the camera or the screen. For the
    screen you choose what to share each time: the macOS system picker on
    macOS 15 and later, otherwise a small menu of screens and windows;
  - "持续观察": one frame every 30 seconds until you switch it off (a red
    "观察中" badge shows in every open view of the window).
- If the Gateway cannot be reached, the pet shows a small card and retries
  every 5 seconds.

### macOS permissions

The first time you talk or use the camera, macOS asks whether "Electron" may
use the microphone / camera: allow it. Screen frames need **System Settings →
Privacy & Security → Screen & System Audio Recording**: enable Electron (or the
terminal you started it from), then restart the pet. Without that permission
macOS only shares the desktop wallpaper.

### Security

The page is remote content, so the window runs it sandboxed with context
isolation and no Node access; the preload script exposes only a "show menu"
call. Microphone and camera are granted only to the pet window's top-level page
from the Gateway's own origin; screen capture additionally needs a click in the
page and your choice of what to share. The pet never navigates away from the
Gateway (links and redirects elsewhere are blocked) and opens no other windows;
only the owner's window opens, in your browser.

## 中文说明

桌宠是一个透明、无边框、总在最前的小窗口，显示 house 里的一个心智体。它加载主人窗口（house 的
Gateway，`mindform up` 在 8770 端口提供）上的 `pet.html`，和窗口的网页用同一个观看者协议，所以两边看到的是同一个心智体、同一时刻的状态。
她在窗口聚焦的地块里时桌宠显示她；她去了别的地块时，桌宠显示"不在这里 · 在 (i,j)"。你通过桌宠说的话，以你的身份说在那块地里。

在 Mac 上运行：

1. 用 Homebrew 安装 Node.js：`brew install node`
2. 打开一个终端做端口转发并保持开着：`ssh -N -L 8770:localhost:8770 <server>`
   （浏览器打开 <http://localhost:8770/> 能看到天野的家和周围的地块，就说明通了）
3. 把 `pet/` 文件夹放到 Mac 上，然后 `cd pet && npm install && npm start`
   （第一次启动会下载约 100 MB 的 Electron）

拖动角色可以移动窗口，右键（或 `…` 按钮、菜单栏图标）有菜单：总在最前、在浏览器中打开窗口、重新载入、退出。
按住麦克风说话，松开发送；“免提”会一直听；喇叭按钮开关她的声音；眼睛按钮“让她看看”发一帧摄像头或屏幕画面（屏幕每次都由你选择分享哪个屏幕或窗口）；
“持续观察”每 30 秒发一帧，所有窗口都会显示“观察中”。第一次用麦克风或摄像头时 macOS 会询问权限；
屏幕画面需要在“系统设置 → 隐私与安全性 → 录屏与系统录音”里允许 Electron（或启动它的终端），然后重启桌宠。
换角色：`MINDFORM_AGENT=yui npm start`；Gateway 不在本机监听时用 `MINDFORM_TOKEN` 提供访问令牌。
为了安全，`MINDFORM_URL` 只能是 https 地址，或者指向本机的 http（也就是 SSH 隧道）。
