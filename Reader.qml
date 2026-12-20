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
  // "bar" shows the sentence; "orb" shrinks the reader to a glowing circle with no text.
  // Remembered in config.toml (`view`), so every read opens the way the last one was left.
  property string view: "bar"
  property real viewHoldUntil: 0  // a switch made here wins over older state for a moment
  readonly property bool orb: root.view === "orb"
  readonly property int orbSize: Style.space(60)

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
    if (root.orb && !card.morphing) return ""      // the orb shows no text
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
    if (p.view && Date.now() > root.viewHoldUntil) root.applyView(p.view === "orb" ? "orb" : "bar")
    if (newSentence) { root.pausedFor = 0; root.progress = 0 }
    if (newSentence && root.orb && root.status === "speaking") hop.restart()
    root.paused = !!p.paused
    if (root.paused && !wasPaused) root.pausedAt = Date.now()
    if (!root.paused && wasPaused) root.pausedFor += Date.now() - root.pausedAt
    if (root.status === "empty") { emptyTimer.restart(); if (root.orb) shake.restart() }
  }

  // Everything runs from the plugin folder: the client sits beside this file.
  readonly property string client: decodeURIComponent(Qt.resolvedUrl("bin/speakup").toString().replace(/^file:\/\//, ""))
  function send(args) { Quickshell.execDetached(["python3", "-I", root.client].concat(args)) }
  // Change shape at once; the reader saves the choice and echoes it back in its state.
  // Turn the shape animation on before the size changes, so it always runs.
  function applyView(v) {
    if (v === root.view) return
    card.morphing = true
    morphDone.restart()
    root.view = v
  }
  function setView(v) {
    root.applyView(v)
    root.viewHoldUntil = Date.now() + 1500
    root.send(["view", v])
  }

  component Chip: Rectangle {
    id: chip
    property string label: ""
    property bool strong: false
    property bool small: false
    signal clicked()
    signal wheel(int dir)
    height: small ? Style.space(22) : Style.space(26)
    width: Math.max(height, chipText.implicitWidth + Style.space(small ? 12 : 16))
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
      font.pixelSize: chip.small ? Style.font.bodySmall : Style.font.body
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
    mask: Region {
      item: card
      Region { item: capsule.shown ? capsule : null }
    }

    // Edge glow that follows the voice. While speaking, the bright band travels the
    // border once per sentence (its position is how far through the sentence you are)
    // and the halo swells with the voice's actual loudness. Loading is a slow comet;
    // paused freezes the band and lets the halo sink to an ember. It is the reader's
    // signature, so it runs even when shell animations are off; `glow = false` keeps it still.
    Item {
      id: glow
      readonly property int spread: Style.space(28)
      readonly property real r: Math.max(card.radius, 0)
      readonly property bool live: root.opened && root.glowOn
      property real angle: 90         // gradient angles run counter-clockwise: 90 = top centre
      property real level: 0.35       // halo strength 0..1, smoothed
      property real ember: 0.22
      // The orb is a circle, so its light is the same ring picture turned round: nothing
      // is repainted or blurred again. The bar still moves the gradient itself.
      readonly property bool turning: root.orb && !card.morphing
      readonly property bool swaying: root.orb && root.status === "loading"   // no light yet
      property real spin: 0           // degrees clockwise, orb only
      property real flow: 0           // the orb's fluid: how far it has moved
      property real pulse: 0          // the orb's fluid: each syllable, 0..1
      function point(p) {
        if (glow.turning) { glow.angle = 90; glow.spin = 360 * (((p % 1) + 1) % 1) }
        else { glow.spin = 0; glow.angle = glow.perimeterAngle(p) }
      }
      transform: Translate { y: card.lift + card.doze }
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

      // Loading: one slow comet lap every 3.2 s. The orb sways instead.
      onLapChanged: if (root.status === "loading") glow.point(glow.lap)
      NumberAnimation on lap {
        id: comet
        from: 0; to: 1
        duration: 3200
        loops: Animation.Infinite
        running: glow.live && root.status === "loading" && !root.orb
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
          var target, loud = 0
          if (root.paused) {
            target = glow.ember
          } else if (root.status === "speaking" && root.duration > 0) {
            glow.point(root.progress)
            var t = (Date.now() - root.started - root.pausedFor) / 1000
            var i = Math.floor(t * 30)
            var d = i >= 0 && i < root.env.length ? root.env.charCodeAt(i) - 48 : 0
            loud = d / 9
            target = 0.25 + 0.75 * loud
          } else if (root.status === "loading") {
            target = 0.4
          } else {
            target = 0.3
          }
          // Slow both ways, so it follows phrases rather than flickering with syllables.
          glow.level += (target - glow.level) * (target > glow.level ? 0.08 : 0.03)
          if (root.orb) {
            // The fluid follows syllables, quicker than the halo, and flows faster when loud.
            glow.pulse += (loud - glow.pulse) * (loud > glow.pulse ? 0.5 : 0.28)
            glow.flow += 0.033 * (root.paused ? 0.12 : 0.6 + 1.5 * glow.level)
          }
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
              // Positions run counter-clockwise from the head while the light travels
              // clockwise: a short accent tail trails behind it and fades into the
              // theme's muted track; ahead of it the track stays quiet.
              GradientStop { position: 0.00; color: Commons.Color.accent }
              GradientStop { position: 0.06; color: Util.alpha(Commons.Color.accent, 0.7) }
              GradientStop { position: 0.20; color: Util.alpha(Commons.Color.accent, 0) }
              GradientStop { position: 0.985; color: Util.alpha(Commons.Color.accent, 0) }
              GradientStop { position: 1.00; color: Commons.Color.accent }
            }
          }
        }
      }

      // A thick ring feeds the halo; a thin one draws the lit edge.
      Ring { id: haloRing; lineWidth: Style.space(10) }
      Ring { id: edgeRing; lineWidth: Math.max(2, Style.space(2.5)) }

      MultiEffect {
        anchors.fill: haloRing
        source: haloRing
        blurEnabled: true
        blur: 1.0
        blurMax: 64
        blurMultiplier: 0.6
        rotation: glow.spin
        opacity: glow.swaying ? 0 : root.glowOn ? 0.35 * glow.level : 0.2
      }
      MultiEffect {
        anchors.fill: edgeRing
        source: edgeRing
        rotation: glow.spin
        opacity: glow.swaying ? 0 : 1
      }
    }

    BorderSurface {
      id: card
      // Changes shape between the bar and the orb: the text fades first, then the size
      // and corners move together; going back, the text returns once the shape settles.
      property bool morphing: false
      readonly property real barHeight: card.borderTop + root.pad + body.height + Style.space(14) + controls.height + root.pad + card.borderBottom
      width: root.orb ? root.orbSize : root.cardWidth
      height: root.orb ? root.orbSize : card.barHeight
      Timer { id: morphDone; interval: Style.duration(340); onTriggered: card.morphing = false }
      // The orb's own small movements. Each is drawn once and only moved, and each takes
      // its length from Style.duration, so they go when shell animations are off.
      property real lift: 0           // a hop as every sentence starts
      property real doze: root.orb && root.paused ? Math.round(Style.space(3)) : 0   // sinks while paused
      Behavior on doze { NumberAnimation { duration: Style.duration(220); easing.type: Easing.OutCubic } }
      transform: Translate { y: card.lift + card.doze }
      SequentialAnimation {
        id: hop
        NumberAnimation { target: card; property: "lift"; to: -Style.space(5); duration: Style.duration(110); easing.type: Easing.OutCubic }
        NumberAnimation { target: card; property: "lift"; to: 0; duration: Style.duration(170); easing.type: Easing.InOutSine }
      }
      // While the first sentence is being voiced, the orb sways from side to side.
      SequentialAnimation {
        id: sway
        loops: Animation.Infinite
        running: root.orb && root.status === "loading" && Style.duration(300) > 0
        onRunningChanged: if (!running) card.anchors.horizontalCenterOffset = 0
        NumberAnimation { target: card; property: "anchors.horizontalCenterOffset"; to: -Style.space(3); duration: Style.duration(300); easing.type: Easing.InOutSine }
        NumberAnimation { target: card; property: "anchors.horizontalCenterOffset"; to: Style.space(3); duration: Style.duration(300); easing.type: Easing.InOutSine }
      }
      Behavior on width {
        enabled: card.morphing
        SequentialAnimation {
          PauseAnimation { duration: root.orb ? Style.duration(80) : 0 }
          NumberAnimation { duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
        }
      }
      Behavior on height {
        enabled: card.morphing
        SequentialAnimation {
          PauseAnimation { duration: root.orb ? Style.duration(80) : 0 }
          NumberAnimation { duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
        }
      }
      Behavior on radius {
        enabled: card.morphing
        SequentialAnimation {
          PauseAnimation { duration: root.orb ? Style.duration(80) : 0 }
          NumberAnimation { duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
        }
      }
      anchors.horizontalCenter: parent.horizontalCenter
      // The orb waits at the top of the screen, just under the bar; the reading bar sits
      // near the bottom like a subtitle. Switching between them glides from one to the other.
      y: root.orb ? Style.bar.sizeHorizontal + Style.space(20) : parent.height - height - Style.space(110)
      Behavior on y {
        enabled: card.morphing
        SequentialAnimation {
          PauseAnimation { duration: root.orb ? Style.duration(80) : 0 }
          NumberAnimation { duration: Style.duration(240); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
        }
      }
      z: 1                            // above the orb's controls capsule, which sits behind it
      // "Nothing selected" in the orb: one short shake, beside the hint above it.
      SequentialAnimation {
        id: shake
        NumberAnimation { target: card; property: "anchors.horizontalCenterOffset"; to: -Style.space(6); duration: 50 }
        NumberAnimation { target: card; property: "anchors.horizontalCenterOffset"; to: Style.space(6); duration: 80 }
        NumberAnimation { target: card; property: "anchors.horizontalCenterOffset"; to: -Style.space(3); duration: 70 }
        NumberAnimation { target: card; property: "anchors.horizontalCenterOffset"; to: 0; duration: 60 }
      }
      color: Util.alpha(Commons.Color.background, 0.97)
      // The theme's own border, dimmed while the glow runs so the travelling
      // light is what lights the edge.
      borderSpec: {
        var spec = Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
        if (!root.glowOn) return spec
        return { color: Commons.Color.muted, widths: spec.widths, gradient: null }   // the track the light runs along
      }
      radius: root.orb ? root.orbSize / 2 : Style.cornerRadius
      opacity: root.opened ? 1 : 0
      scale: root.opened ? 1 : (root.orb ? 0.9 : 0.97)
      Behavior on opacity { NumberAnimation { duration: Style.duration(root.opened ? 180 : 120); easing.type: Easing.OutCubic } }
      // The orb springs open a little past its size and settles; the bar just eases in.
      Behavior on scale {
        NumberAnimation {
          duration: Style.duration(root.orb && root.opened ? 260 : 180)
          easing.type: root.orb && root.opened ? Easing.OutBack : Easing.OutCubic
          easing.overshoot: 2.4
        }
      }

      // The sentence, in a three-line window that scrolls with the reading
      // so the spoken word stays in view, however long the sentence is.
      Item {
        id: body
        x: card.borderLeft + root.pad
        y: card.borderTop + root.pad
        width: root.cardWidth - card.borderLeft - card.borderRight - 2 * root.pad
        height: Math.min(sentence.contentHeight, sentence.lineH * 3)
        clip: true
        opacity: root.orb ? 0 : 1
        visible: opacity > 0
        Behavior on opacity {
          SequentialAnimation {
            PauseAnimation { duration: root.orb ? 0 : Style.duration(240) }
            NumberAnimation { duration: Style.duration(root.orb ? 80 : 140) }
          }
        }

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
        visible: root.status !== "empty" && opacity > 0
        opacity: body.opacity
        x: card.borderLeft + root.pad
        y: body.y + body.height + Style.space(14)
        width: body.width
        height: root.status !== "empty" ? Style.space(26) : 0   // not tied to the fade, so the bar never jumps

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
          Chip { label: "Shrink"; onClicked: root.setView("orb") }
        }
      }

      // ---------- orb ----------
      // A fluid in the theme's accent and its two neighbouring hues. The voice stirs it:
      // loudness over a phrase brightens and speeds it, each syllable swells it. It is
      // drawn by one small shader (shaders/fluid.frag); only three numbers change per frame.
      ShaderEffect {
        id: fluid
        readonly property bool glyph: orbMouse.containsMouse || root.paused
        function hue(shift, lighter) {
          var a = Commons.Color.accent, h = a.hslHue < 0 ? 0 : a.hslHue
          return Qt.hsla((h + shift + 1) % 1, a.hslSaturation, Math.min(0.9, a.hslLightness + lighter), 1)
        }
        property real flow: glow.flow
        property real level: glow.level
        property real pulse: glow.pulse
        property color c1: Commons.Color.accent
        property color c2: fluid.hue(0.11, 0.08)
        property color c3: fluid.hue(-0.11, 0.04)
        anchors.centerIn: parent
        width: root.orbSize - card.borderLeft - card.borderRight
        height: width
        visible: opacity > 0
        opacity: root.orb && !card.morphing ? (fluid.glyph ? 0.4 : 1) : 0   // dims under the pause glyph
        Behavior on opacity { NumberAnimation { duration: Style.duration(160) } }
        fragmentShader: Qt.resolvedUrl("shaders/fluid.frag.qsb")
      }
      // If the shader cannot load, the plain accent disc stands in.
      Rectangle {
        anchors.centerIn: parent
        width: root.orbSize * 0.56
        height: width
        radius: width / 2
        color: Commons.Color.accent
        visible: fluid.status === ShaderEffect.Error
        opacity: root.orb && !card.morphing ? (root.paused ? 0.10 : 0.08 + 0.32 * glow.level) : 0
        scale: 0.8 + 0.25 * glow.level
      }
      // Pause or resume by clicking the orb; scroll on it for speed.
      MouseArea {
        id: orbMouse
        anchors.fill: parent
        enabled: root.orb
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: root.send(["pause"])
        onWheel: function(e) { root.send(["speed", e.angleDelta.y > 0 ? "+" : "-"]) }
      }
      // The glyph shows only on hover or while paused: two bars to pause, a triangle to resume.
      Item {
        anchors.centerIn: parent
        width: Style.space(16); height: width
        opacity: root.orb && !card.morphing && (orbMouse.containsMouse || root.paused) ? 0.9 : 0
        Behavior on opacity { NumberAnimation { duration: Style.duration(140) } }
        Row {
          anchors.centerIn: parent
          spacing: Style.space(4)
          visible: !root.paused
          Rectangle { width: Style.space(4); height: Style.space(14); radius: 1; color: root.ink }
          Rectangle { width: Style.space(4); height: Style.space(14); radius: 1; color: root.ink }
        }
        Shape {
          anchors.fill: parent
          id: resume
          visible: root.paused
          preferredRendererType: Shape.CurveRenderer
          ShapePath {
            strokeWidth: 0
            fillColor: root.ink
            startX: resume.width * 0.22; startY: 0
            PathLine { x: resume.width; y: resume.height / 2 }
            PathLine { x: resume.width * 0.22; y: resume.height }
            PathLine { x: resume.width * 0.22; y: 0 }
          }
        }
      }
    }

    // The orb's controls: a slim capsule behind it that shows while the pointer is
    // on the orb or the capsule, with a hole in the middle for the orb itself.
    Rectangle {
      id: capsule
      readonly property bool hovered: orbMouse.containsMouse || capHover.hovered
      property bool shown: false
      onHoveredChanged: if (hovered) { hideCapsule.stop(); shown = true } else hideCapsule.restart()
      Timer { id: hideCapsule; interval: 300; onTriggered: capsule.shown = false }
      z: 0.5                          // above the glow, under the orb
      visible: opacity > 0
      opacity: shown && root.orb && root.opened && root.status !== "empty" && !card.morphing ? 1 : 0
      Behavior on opacity { NumberAnimation { duration: Style.duration(150); easing.type: Easing.OutCubic } }
      anchors.horizontalCenter: card.horizontalCenter
      y: card.y + (card.height - height) / 2
      height: Style.space(32)
      width: capRow.width + Style.space(12)
      radius: height / 2
      color: Util.alpha(Commons.Color.background, 0.94)
      border.width: 1
      border.color: Util.alpha(root.ink, 0.12)
      HoverHandler { id: capHover }
      Row {
        id: capRow
        anchors.centerIn: parent
        spacing: Style.space(5)
        Chip {
          small: true; strong: true
          label: root.voice
          onClicked: root.send(["voice", "next"])
          onWheel: function(d) { root.send(["voice", d > 0 ? "prev" : "next"]) }
        }
        Chip { small: true; label: "−"; onClicked: root.send(["speed", "-"]) }
        Text {
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: Commons.I18n.formatNumber(root.speed, 2) + "×"
          color: root.ink
          font.family: Style.font.family
          font.pixelSize: Style.font.bodySmall
        }
        Chip { small: true; label: "+"; onClicked: root.send(["speed", "+"]) }
        Item { width: root.orbSize + Style.space(10); height: 1 }     // where the orb sits
        Chip { small: true; label: "Stop"; onClicked: root.send(["stop"]) }
        Chip { small: true; label: "Expand"; onClicked: root.setView("bar") }
      }
    }

    // "Nothing selected" has no room in the orb, so a one-line hint shows under it.
    Rectangle {
      readonly property bool on: root.orb && root.status === "empty"
      anchors.horizontalCenter: card.horizontalCenter
      y: card.y + card.height + Style.space(12)
      width: hint.implicitWidth + Style.space(24)
      height: hint.implicitHeight + Style.space(12)
      radius: height / 2
      visible: opacity > 0
      opacity: on ? 1 : 0
      Behavior on opacity { NumberAnimation { duration: Style.duration(140) } }
      color: Util.alpha(Commons.Color.background, 0.97)
      border.width: 1
      border.color: Util.alpha(root.ink, 0.14)
      Text {
        id: hint
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: "Select some text first"
        color: root.ink
        font.family: Style.font.family
        font.pixelSize: Style.font.body
      }
    }
  }
}
