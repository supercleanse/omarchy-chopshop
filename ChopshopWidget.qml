import QtQuick
import qs.Ui

// A bar button that opens Chopshop. Its icon is the Chopshop mark (a waveform
// with a cleaver through it), drawn in the bar's own color. Before Chopshop is
// installed, the button runs install.sh in a floating terminal instead.
BarWidget {
  id: root
  moduleName: "supercleanse.chopshop"

  readonly property string pluginDir: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, "").replace(/\/$/, ""))

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    tooltipText: "Chopshop"
    iconComponent: Canvas {
      id: mark
      property color ink: button.foreground
      onInkChanged: requestPaint()
      onWidthChanged: requestPaint()
      onHeightChanged: requestPaint()
      onPaint: {
        var ctx = getContext("2d")
        var s = Math.min(width, height) / 256
        ctx.reset()
        ctx.save()
        ctx.translate((width - 256 * s) / 2, (height - 256 * s) / 2)
        ctx.scale(s, s)
        ctx.fillStyle = ink
        // The waveform: bars of varying height, with a gap where the blade falls.
        var bars = [[20, 60], [44, 110], [68, 170], [92, 120], [164, 140], [188, 190], [212, 90], [236, 50]]
        for (var i = 0; i < bars.length; i++) {
          var x = bars[i][0], h = bars[i][1]
          ctx.fillRect(x - 7, 128 - h / 2, 14, h)
        }
        // The cleaver: a broad blade with a handle, tilted into the cut.
        ctx.save()
        ctx.translate(128, 128)
        ctx.rotate(-Math.PI / 7)
        ctx.beginPath()
        ctx.moveTo(-26, -118)
        ctx.lineTo(30, -118)
        ctx.lineTo(30, 30)
        ctx.quadraticCurveTo(30, 62, 0, 62)
        ctx.lineTo(-26, 62)
        ctx.closePath()
        ctx.fill()
        ctx.fillRect(-10, 62, 20, 60)
        ctx.restore()
        ctx.restore()
      }
    }
    onPressed: function(b) {
      root.bar.run("if command -v chopshop >/dev/null; then setsid uwsm-app -- chopshop >/dev/null 2>&1; "
                   + "else omarchy-launch-floating-terminal-with-presentation "
                   + "'" + root.pluginDir + "/install.sh && (setsid uwsm-app -- chopshop >/dev/null 2>&1 &)'; fi")
    }
  }
}
