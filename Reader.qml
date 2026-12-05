import QtQuick
import QtQuick.Effects
import QtQuick.Shapes
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The reader shows the sentence it is speaking, lighting each word as it goes.
// Spoken words take the full text colour; upcoming words wait at low contrast.
Item {
  id: root

  property string status: "idle"
  property string text: ""
  property int index: 0
  property int count: 0
  property real duration: 0       // seconds of audio for this sentence
  property real started: 0        // epoch ms the sentence began
  property bool paused: false
  property real pausedAt: 0
  property real pausedFor: 0      // ms spent paused within this sentence
  property string voice: "F1"
  property real speed: 1.0
  property real progress: 0       // 0..1 through the current sentence
  property string env: ""         // the voice's loudness, one digit per 1/30 s (from the reader)
  property bool glowOn: true      // `glow = false` in config.toml keeps the edge still

  readonly property bool opened: status === "loading" || status === "speaking" || status === "empty"
  readonly property color ink: Commons.Color.popups.text
  readonly property int pad: Style.space(18)
  readonly property int cardWidth: Style.space(560)
  // StyledText ignores alpha, so the waiting words get a solid colour mixed on the card.
  readonly property string dimHex: {
    var c = Qt.tint(Commons.Color.background, Util.alpha(root.ink, 0.38))
    function h(v) { var s = Math.round(v * 255).toString(16); return s.length < 2 ? "0" + s : s }
    return "#" + h(c.r) + h(c.g) + h(c.b)
  }
  readonly property var words: root.text.split(/(\s+)/)

  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;")
  }

  // Lights words by share of characters spoken: a fair stand-in for timing
  // when the model gives none.
  readonly property string rendered: {
    var total = root.text.length, upto = total * root.progress, seen = 0, lit = "", dim = ""
    for (var i = 0; i < words.length; i++) {
      var w = words[i]
      if (seen + w.length / 2 <= upto) lit += w; else dim += w
      seen += w.length
    }
    return "<font color='" + String(ink) + "'>" + esc(lit) + "</font>"
         + "<font color='" + root.dimHex + "'>" + esc(dim) + "</font>"
  }

  property string lastJson: ""

  function update(json) {
    if (json === root.lastJson) return    // the file is re-read while open; act on changes only
    root.lastJson = json
    var p
    try { p = JSON.parse(json) } catch (e) { return }
    var newSentence = Number(p.started || 0) !== root.started
    var wasPaused = root.paused
    root.status = String(p.status || "idle")
    root.text = String(p.text || "").slice(0, 600)
    root.index = Number(p.index || 0)
    root.count = Number(p.count || 0)
    root.duration = Number(p.duration || 0)
    root.env = String(p.env || "").replace(/[^0-9]/g, "").slice(0, 20000)
    root.started = Number(p.started || 0)
    if (p.voice) root.voice = String(p.voice).slice(0, 4)
    if (p.speed) root.speed = Number(p.speed)
    if (p.glow !== undefined) root.glowOn = !!p.glow
    if (newSentence) { root.pausedFor = 0; root.progress = 0 }
    root.paused = !!p.paused
    if (root.paused && !wasPaused) root.pausedAt = Date.now()
    if (!root.paused && wasPaused) root.pausedFor += Date.now() - root.pausedAt
    if (root.status === "empty") emptyTimer.restart()
  }

  // Everything runs from the plugin folder: the client sits beside this file.
  readonly property string client: decodeURIComponent(Qt.resolvedUrl("bin/speakup").toString().replace(/^file:\/\//, ""))
  function send(args) { Quickshell.execDetached(["python3", "-I", root.client].concat(args)) }

  // The shortcut is a runtime Hyprland binding: added here, never written to any file.
  // Unloading disables only SpeakUp's own binding handle in Hyprland's Lua state; it never
  // unbinds the key combination, so a binding that has replaced it is left alone. It runs
  // hyprctl directly because `omarchy plugin remove` deletes the plugin files at once.
  Process {
    id: applyShortcut
    command: ["python3", "-I", root.client, "shortcut", "apply"]
  }
  Component.onCompleted: applyShortcut.running = true
  Component.onDestruction: Quickshell.execDetached(["hyprctl", "eval",
    "if speakup_shortcut then speakup_shortcut:set_enabled(false) speakup_shortcut = nil end"])
  Timer {
    id: rebindTimer
    interval: 300                       // let the reload finish before binding again
    onTriggered: applyShortcut.running = true
  }
  Connections {
    target: Hyprland
    function onRawEvent(event) {
      if (event && String(event.name) === "configreloaded") rebindTimer.restart()
    }
  }

  Timer {
    id: emptyTimer
    interval: 1600
    onTriggered: if (root.status === "empty") root.status = "idle"
  }

  Timer {
    interval: 40
    repeat: true
    running: root.status === "speaking" && !root.paused && root.duration > 0
    onTriggered: root.progress = Math.min(1, (Date.now() - root.started - root.pausedFor) / (root.duration * 1000))
  }

  // The reader publishes its state to a file only this user can read, so the
  // text being spoken never travels through command-line arguments.
  FileView {
    id: stateFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/speakup-state.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: root.update(stateFile.text())
  }

  // The file is replaced atomically; after a replace some watchers lose track
  // of it, so look again while the bar is up.
  Timer {
    interval: 250
    repeat: true
    running: root.opened
    onTriggered: stateFile.reload()
  }

  ShellIpc {
    target: "speakup"
    function state(): string { return root.status }
  }

  OverlayWindow {
    shown: root.opened
    shownKeyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "speakup"
    mask: Region { item: card }

    // Edge glow that follows the voice. While speaking, the bright band travels the
    // border once per sentence (its position is how far through the sentence you are)
    // and the halo swells with the voice's actual loudness. Loading is a slow comet;
    // paused freezes the band and lets the halo sink to an ember. It is the reader's
    // signature, so it runs even when shell animations are off; `glow = false` keeps it still.
    Item {
      id: glow
      readonly property int spread: Style.space(28)
      readonly property real r: Math.max(Style.cornerRadius, 0)
      readonly property bool live: root.opened && root.glowOn
      property real angle: 90         // gradient angles run counter-clockwise: 90 = top centre
      property real level: 0.35       // halo strength 0..1, smoothed
      property real ember: 0.22
      x: card.x - spread
      y: card.y - spread
      width: card.width + 2 * spread
      height: card.height + 2 * spread
      opacity: root.opened ? 1 : 0
      scale: card.scale
      Behavior on opacity { NumberAnimation { duration: Style.duration(root.opened ? 240 : 120); easing.type: Easing.OutCubic } }

      // The angle (screen degrees, from the centre) of the point a fraction `p` of the
      // way around the border, starting at top centre and running clockwise. Using
      // distance along the edge keeps the band's speed even on a wide card.
      function perimeterAngle(p) {
        var w = card.width, h = card.height, per = 2 * (w + h)
        var d = ((p % 1) + 1) % 1 * per, x, y
        if (d < w / 2)               { x = d;                 y = -h / 2 }
        else if (d < w / 2 + h)      { x = w / 2;             y = d - w / 2 - h / 2 }
        else if (d < 1.5 * w + h)    { x = w / 2 - (d - w / 2 - h); y = h / 2 }
        else if (d < 1.5 * w + 2 * h) { x = -w / 2;           y = h / 2 - (d - 1.5 * w - h) }
        else                         { x = d - 1.5 * w - 2 * h - w / 2; y = -h / 2 }
        return -Math.atan2(y, x) * 180 / Math.PI   // the gradient's angle runs counter-clockwise
      }
      property real lap: 0            // loading comet, 0..1 per lap

      // Loading: one slow comet lap every 2.4 s.
      onLapChanged: if (root.status === "loading") glow.angle = glow.perimeterAngle(glow.lap)
      NumberAnimation on lap {
        id: comet
        from: 0; to: 1
        duration: 2400
        loops: Animation.Infinite
        running: glow.live && root.status === "loading"
      }
      // Paused: the halo breathes very slowly around a low ember.
      SequentialAnimation on ember {
        loops: Animation.Infinite
        running: glow.live && root.paused
        NumberAnimation { to: 0.30; duration: 2600; easing.type: Easing.InOutSine }
        NumberAnimation { to: 0.16; duration: 2600; easing.type: Easing.InOutSine }
      }
      // Speaking: follow progress and loudness, rising fast and falling slowly.
      Timer {
        interval: 33
        repeat: true
        running: glow.live
        onTriggered: {
          var target
          if (root.paused) {
            target = glow.ember
          } else if (root.status === "speaking" && root.duration > 0) {
            glow.angle = glow.perimeterAngle(root.progress)
            var t = (Date.now() - root.started - root.pausedFor) / 1000
            var i = Math.floor(t * 30)
            var d = i >= 0 && i < root.env.length ? root.env.charCodeAt(i) - 48 : 0
            target = 0.18 + 0.82 * d / 9
          } else if (root.status === "loading") {
            target = 0.4
          } else {
            target = 0.3
          }
          glow.level += (target - glow.level) * (target > glow.level ? 0.55 : 0.12)
        }
      }

      component Ring: Item {
        id: ringItem
        property real lineWidth: 2
        anchors.fill: parent
        visible: false
        layer.enabled: true
        Shape {
          x: glow.spread; y: glow.spread
          width: card.width; height: card.height
          preferredRendererType: Shape.CurveRenderer
          ShapePath {
            strokeWidth: ringItem.lineWidth
            fillColor: "transparent"
            joinStyle: ShapePath.RoundJoin
            PathRectangle { x: 0; y: 0; width: card.width; height: card.height; radius: glow.r }
            strokeGradient: ConicalGradient {
              centerX: card.width / 2; centerY: card.height / 2
              angle: glow.angle
              // Positions run counter-clockwise from the head while the band travels
              // clockwise, so the long tail (just above 0) trails behind it and only a
              // short glow (just below 1) leads.
              GradientStop { position: 0.00; color: Qt.lighter(Commons.Color.accent, 1.55) }
              GradientStop { position: 0.035; color: Commons.Color.accent }
              GradientStop { position: 0.14; color: Util.alpha(Commons.Color.accent, 0.45) }
              GradientStop { position: 0.38; color: Util.alpha(Commons.Color.accent, 0.08) }
              GradientStop { position: 0.90; color: Util.alpha(Commons.Color.accent, 0.06) }
              GradientStop { position: 0.975; color: Util.alpha(Commons.Color.accent, 0.4) }
              GradientStop { position: 1.00; color: Qt.lighter(Commons.Color.accent, 1.55) }
            }
          }
        }
      }

      // A thick ring feeds the halo; a thin one draws the lit edge.
      Ring { id: haloRing; lineWidth: Style.space(18) }
      Ring { id: edgeRing; lineWidth: Math.max(2, Style.space(2.5)) }

      MultiEffect {
        anchors.fill: haloRing
        source: haloRing
        blurEnabled: true
        blur: 1.0
        blurMax: 64
        blurMultiplier: 0.6
        brightness: 0.2 + 0.45 * glow.level
        opacity: root.glowOn ? 0.25 + 0.75 * glow.level : 0.75
        scale: 1 + 0.035 * glow.level
      }
      MultiEffect {
        anchors.fill: edgeRing
        source: edgeRing
      }
    }

    BorderSurface {
      id: card
      width: root.cardWidth
      height: card.borderTop + root.pad + body.height + Style.space(14) + controls.height + root.pad + card.borderBottom
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.bottom: parent.bottom
      anchors.bottomMargin: Style.space(110)
      color: Util.alpha(Commons.Color.background, 0.97)
      // The theme's own border, dimmed while the glow runs so the travelling
      // light is what lights the edge.
      borderSpec: {
        var spec = Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
        if (!root.glowOn) return spec
        return { color: Util.alpha(spec.color, 0.3), widths: spec.widths, gradient: null }
      }
      radius: Style.cornerRadius
      opacity: root.opened ? 1 : 0
      scale: root.opened ? 1 : 0.97
      Behavior on opacity { NumberAnimation { duration: Style.duration(root.opened ? 180 : 120); easing.type: Easing.OutCubic } }
      Behavior on scale { NumberAnimation { duration: Style.duration(180); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }

      // The sentence, in a three-line window that scrolls with the reading
      // so the spoken word stays in view, however long the sentence is.
      Item {
        id: body
        x: card.borderLeft + root.pad
        y: card.borderTop + root.pad
        width: card.width - card.borderLeft - card.borderRight - 2 * root.pad
        height: Math.min(sentence.contentHeight, sentence.lineH * 3)
        clip: true

        Text {
          id: sentence
          readonly property real lineH: sentence.contentHeight / Math.max(1, sentence.lineCount)
          width: parent.width
          y: {
            if (sentence.lineCount <= 3) return 0
            var line = Math.floor(root.progress * sentence.lineCount)
            var top = Math.max(0, Math.min(line - 1, sentence.lineCount - 3))
            return -top * sentence.lineH
          }
          Behavior on y { NumberAnimation { duration: Style.duration(220); easing.type: Easing.OutCubic } }
          textFormat: root.status === "speaking" ? Text.StyledText : Text.PlainText
          text: root.status === "empty" ? "Select some text first, then press Super + Ctrl + /"
              : root.status === "speaking" ? root.rendered
              : root.text
          color: root.status === "speaking" ? root.ink : Util.alpha(root.ink, 0.5)
          font.family: Style.font.family
          font.pixelSize: Style.font.title
          lineHeight: 1.18
          wrapMode: Text.WordWrap

          // While the first sentence is being voiced, the text breathes once a second.
          SequentialAnimation on opacity {
            running: root.status === "loading"
            loops: Animation.Infinite
            alwaysRunToEnd: true
            NumberAnimation { to: 0.55; duration: Style.duration(500); easing.type: Easing.InOutSine }
            NumberAnimation { to: 1; duration: Style.duration(500); easing.type: Easing.InOutSine }
          }
        }
      }

      Item {
        id: controls
        visible: root.status !== "empty"
        x: card.borderLeft + root.pad
        y: body.y + body.height + Style.space(14)
        width: body.width
        height: visible ? Style.space(26) : 0

        component Chip: Rectangle {
          id: chip
          property string label: ""
          property string hint: ""
          property bool strong: false
          signal clicked()
          signal wheel(int dir)
          height: Style.space(26)
          width: Math.max(height, chipText.implicitWidth + Style.space(16))
          radius: Math.min(Style.cornerRadius, height / 2)
          color: mouse.containsMouse ? Util.alpha(root.ink, 0.12) : (strong ? Util.alpha(Commons.Color.accent, 0.18) : "transparent")
          border.width: strong ? 0 : 1
          border.color: Util.alpha(root.ink, 0.16)
          Text {
            id: chipText
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: chip.label
            color: chip.strong ? Commons.Color.accent : root.ink
            font.family: Style.font.family
            font.pixelSize: Style.font.body
            font.bold: chip.strong
          }
          MouseArea {
            id: mouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: chip.clicked()
            onWheel: function(e) { chip.wheel(e.angleDelta.y > 0 ? 1 : -1) }
          }
        }

        Row {
        spacing: Style.space(6)
        anchors.left: parent.left
        Chip {
          strong: true
          label: "Voice " + root.voice
          onClicked: root.send(["voice", "next"])
          onWheel: function(d) { root.send(["voice", d > 0 ? "prev" : "next"]) }
        }
        Chip { label: "−"; onClicked: root.send(["speed", "-"]) }
        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: Commons.I18n.formatNumber(root.speed, 2) + "×"
          color: root.ink
          font.family: Style.font.family
          font.pixelSize: Style.font.body
        }
        Chip { label: "+"; onClicked: root.send(["speed", "+"]) }
        }

        Row {
          id: endGroup
          anchors.right: parent.right
          spacing: Style.space(6)
          Text {
            anchors.verticalCenter: parent.verticalCenter
            visible: root.count > 1
            textFormat: Text.PlainText
            text: (root.index + 1) + " of " + root.count
            color: Util.alpha(root.ink, 0.55)
            font.family: Style.font.family
            font.pixelSize: Style.font.body
            rightPadding: Style.space(6)
          }
          Chip { label: root.paused ? "Resume" : "Pause"; onClicked: root.send(["pause"]) }
          Chip { label: "Stop"; onClicked: root.send(["stop"]) }
        }
      }
    }
  }
}
