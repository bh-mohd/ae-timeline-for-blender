![AE Timeline for Blender](Cover.jpg)

# AE Timeline for Blender

A timeline that looks and works like the one in Adobe After Effects, as an editor of its own inside Blender.
Every object is a layer, with in and out points, keyframes, markers, labels, parenting, a value graph and a speed graph.
An open layer shows the properties of its type: those of a light, a camera, a text and so on, and the bones of a character.

Version 1.0, for Blender 5.0 and newer.

![The AE Timeline below the 3D view in Blender](docs/blender.png)

## Contents

- [Screenshots](#screenshots)
- [Install](#install)
- [What a layer shows](#what-a-layer-shows)
- [Mouse](#mouse)
- [Shortcuts](#shortcuts)
  - [Layers](#layers)
  - [Keyframes, time and view](#keyframes-time-and-view)
- [Speed graph](#speed-graph)
- [Good to know](#good-to-know)
- [Development](#development)
- [Credits and license](#credits-and-license)

## Screenshots

Open a layer to see what is animated most for its type: here a material, the bones of a character and a light.
The values follow the playhead.

![Layers are opened one after the other, then the playhead is dragged](docs/layers.gif)

The speed graph shows how fast a layer moves. The yellow handles change speed and influence.

![The value graph becomes the speed graph, then the handles of two keyframes are dragged](docs/speed-graph.gif)

A right-click on a layer opens its menu, with the shortcuts and 16 label colors.

![The right-click menu gives a layer another label color](docs/layer-menu.gif)

## Install

Download `AE.TimeLine.For.Blender.V1.0.zip` from the
[Releases page](https://github.com/bh-mohd/ae-timeline-for-blender/releases/latest). Do not unpack it.

**The fastest way:** drag the ZIP file into the Blender window, drop it, and click **OK**.

**Or from the menu:**

1. In Blender: **Edit > Preferences > Add-ons**, the small arrow at the top right, **Install from Disk...**
2. Choose the ZIP file.

Restart Blender if an older version was installed before.

To open it, choose **AE Timeline** in the editor type menu of any area (in the General column).

## What a layer shows

The arrow of a layer opens its headings, and the arrow of a heading opens its properties. `Ctrl`+click opens or closes
all of them at once. Every layer has **Transform**, and below it what is animated most for its type:

| Type | Properties |
|---|---|
| Mesh | Shape Keys, and the Material: Color, Metallic, Roughness, Emission |
| Text | Size, Character Spacing, Line Spacing, Extrude, Bevel Depth, and the Material |
| Curve | Start, End, Thickness, and the Material |
| Light | its type, Power, Color, Radius; a spot also Beam Angle and Blend, a sun Strength and Angle, an area light its Size |
| Camera | Focal Length, Depth of Field, Focus Distance, F-Stop |
| Speaker | Volume, Pitch |
| Grease Pencil | the opacity of every drawing layer |
| Armature | Bones: one line for each bone with keyframes |

All values are Blender's own. A change in one of Blender's tabs shows here at once, and the other way round.

- A value that does nothing right now is left out: Focus Distance without Depth of Field, Start and End of a curve
  without thickness, or a Roughness that comes from a texture.
- Whatever else has keyframes, set in any of Blender's tabs, is listed under **Other**.
- Dots on a closed heading show where its keyframes are.
- The line of a bone stands for everything that is animated on it. `◆` adds a keyframe with the pose you see.
- A bone you select in the 3D view is selected in the timeline too, and the other way round. To give the keyframes of
  one bone to another: copy them, select the other bone, paste.
- No room for the values? In a narrow panel they are left out: drag the line between the names and the bars to the right.

## Mouse

Buttons light up under the pointer, and an empty box shows what it switches.

| Where | What it does |
|---|---|
| Layer name | click to select, `Shift`+click for a range, `Ctrl`+click to add or take away one, drag to change the order, right-click for the layer menu |
| Eye, dot, lock, ghost | show, solo, lock, shy; on a selected layer they change all selected ones. The ghost at the top hides shy layers |
| Color square | label color |
| Spiral, or the list next to it | drag it onto a layer, or choose one, to make that layer the parent |
| Stopwatch | keyframes on / off |
| `◀` `◆` `▶` | go to the keyframe before, add or remove one here, go to the next one |
| Blue numbers | drag (`Shift` faster, `Ctrl` finer), or click and type |
| Blue time at the top left | the same, to go through time. `205` or `2:05` is 2 seconds and 5 frames, `120f` is frame 120, `+10` goes 10 frames on |
| Color, On / Off | click for the color picker, click to switch |
| List next to a heading | the type of a light, or the material when an object has several |
| Reset, New | sets the whole Transform group back; gives an object its first material |
| Name of a property, bone or heading | click to select all of its keyframes: to ease, copy, move or delete them, or for the graph. `Ctrl`+click for one more |
| Ruler | click or drag to move the playhead. Hold it past the edge to scroll along |
| Column titles | right-click to show or hide columns, drag to move one, drag its edge for the width |
| Layer bar | drag to move the layer with its keyframes, drag an end to trim it |
| Keyframe | click, `Shift`+click, or draw a box to select; drag to move; right-click for easing |
| Marker | drag to move, double-click to edit, `Ctrl`+click to delete |
| Work area (top) | drag the ends or the bar, double-click to reset |
| Mouse wheel | scroll; with `Shift` sideways, with `Alt` zoom. The middle button moves the view |
| Graph line | `Ctrl`+click adds a keyframe; `Alt`+click on a handle breaks it |

Hold `Shift` while dragging layers, keyframes, markers or the playhead to snap.

## Shortcuts

They are those of After Effects, and work while the pointer is over the timeline.

### Layers

For the selected layers.

| Keys | Action |
|---|---|
| `Ctrl+A`, `F2` | select all layers, deselect everything |
| `Ctrl+Up/Down` (+`Shift`) | select the layer above / below (and keep the others selected) |
| `Ctrl+Alt+Up/Down`, or `Ctrl+]` `Ctrl+[` (+`Shift`) | move the layer up / down (to the top / bottom) |
| `Ctrl+C` `Ctrl+X` `Ctrl+V` | copy, cut, paste layers; keyframes when some are selected |
| `Ctrl+D` / `Ctrl+Shift+D` | duplicate / split at the playhead |
| `Delete` | delete the selected keyframes, those of the selected properties and bones, or else the layers |
| `Enter` | rename |
| `Ctrl+Alt+Shift+Y` / `L` / `C` / `T` | new null object / light / camera / text |
| `Ctrl+Alt+Shift+V` | eye on / off |
| `Ctrl+L`, `Ctrl+Shift+L` | lock, unlock all |
| ``Ctrl+` `` | open with everything inside, close |
| `P` `S` `R` `T` `A`, `U` | show one property (`T` is the opacity, or the power of a light), show animated properties |
| `Ctrl+Alt+Home` | anchor point to the middle of the layer, which stays where it is |
| `[` `]`, `Alt+[` `Alt+]` | move / trim the layer to the playhead |
| `Alt+Home`, `Alt+End` | move the layer to the start / end of the scene |
| `Alt+Page Up/Down` (+`Shift`) | move the layer by 1 (10) frames |
| `Ctrl+Alt+B` | work area around the layers, or around everything when none is selected |
| `*` (number pad) or `Ctrl+8` | add a marker; with `Alt` its settings open too |

### Keyframes, time and view

| Keys | Action |
|---|---|
| `Alt+Shift+P/S/R/T` | add or remove a keyframe |
| `Alt+Left/Right` (+`Shift`) | move the selected keyframes by 1 (10) frames |
| `F9`, `Shift+F9`, `Ctrl+Shift+F9` | easy ease, only in, only out |
| `Ctrl+Alt+H` | hold keyframe on / off |
| `Ctrl+Shift+K` | keyframe velocity: type speed and influence |
| `Page Up/Down`, `Ctrl+Left/Right` (+`Shift`) | go 1 (10) frames |
| `J` `K` | previous / next keyframe or marker |
| `I` `O` | in / out point of the layer |
| `Ctrl+Alt+Shift+Left/Right` | previous / next in or out point of any layer |
| `Home` `End` (+`Shift`) | start / end of the scene (of the work area) |
| `B` `N` | work area start / end |
| `=` `-`, `;` | zoom, whole scene / back |
| `Shift+F3`, `Ctrl+F` | graph editor, search |

## Speed graph

Right-click the graph editor, or click **Value Graph** below it, to change to the speed graph. Drag the handle of a
selected key up or down to change its speed and sideways to change its influence; hold `Alt` to change only one side
of the key. Dragging a key moves it in time or changes its speed.

## Good to know

- The ruler counts frames. When 240 or more frames are in view, it counts seconds.
- Trimmed and soloed layers are hidden in the viewport and in renders as long as a timeline is open in some workspace
  of the file. Close the last one, and layers hidden only for that reason show up again.
- While layers are trimmed, or have keyframes for hiding, the timeline turns on Blender's **Render > Lock Interface**:
  the window waits until a render is finished, so that nothing gets in its way. `Esc` stops the render. You can switch it
  off in that menu, and it stays off. The setting goes back by itself when no layer needs it any more, or when the last
  timeline is closed.
- Objects in a collection that is switched off are not listed, for example the helpers of a character rig. Switched off
  means: without its checkbox in the Outliner, or off in viewports and in renders.
- A render on another computer, or from the command line, needs this add-on there too: it shows and hides the trimmed
  layers. Without it, they stay as they were when the file was saved.
- Layers that are linked from another file are listed below the others. They can be looked at but not changed, because
  Blender would not save it. To change one here, make an override: **Object > Library Override > Make** in the 3D View.
- Keyframes that are locked in one of Blender's own editors stay as they are here too.
- Objects that share a material, or the data of a light or camera, share its values and keyframes too, as everywhere in
  Blender. Duplicating a layer copies its data, and its materials when they have keyframes. Keyframes that another layer
  uses as well stay in place when a layer is moved.
- Blender cannot animate the words of a text. The keyframes of Grease Pencil drawings and of NLA strips are not shown.
- The curves of bones are in Blender's own Graph Editor. It shows those of the bones you select here.
- Opacity works with a small node group, **AE Opacity**, that is added to the materials of the layer. It cannot fade
  materials linked from another file, or ones assigned by Geometry Nodes.
- Objects with quaternion rotation have rotation keyframes, but no rotation curves in the graph editor.
- Zoom, columns and open graph are saved in the .blend file, for every scene.

## Development

The add-on is in `addon_ae_timeline`, its tests in `tests`:

```
python -m pytest
blender --background --factory-startup --python-exit-code 1 --python tests/test_in_blender.py
```

## Credits and license

Based on the open-source project [ae-timeline](https://github.com/kureichi/ae-timeline) by kureichi, changed and
extended by [bh-mohd](https://github.com/bh-mohd) in December 2026.

**The code** is free software under the GNU GPL, version 3 or later, see [LICENSE](./LICENSE). You may use, change,
share and sell it under these terms. If you share a changed version, keep these credits, say what you changed and when,
and give the source code along under the same license.

**The cover picture** (`Cover.jpg`, also seen in `docs/blender.png`) is not under the GPL. © 2026 bh-mohd, all rights
reserved. Please ask before you use it anywhere else. The Blender logo on it belongs to the Blender Foundation.

**Names and logos:** Adobe and After Effects are trademarks of Adobe. Blender is a registered trademark of the Blender
Foundation. This project is not made by, connected to or approved by either of them, and the license of the code gives
no right to use their names or logos.
