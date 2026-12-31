# Project: Blender After Effects Timeline Add-on

## 1. Overview & Goals
This project is a Blender Add-on that brings an Adobe After Effects-style timeline and animation workflow into Blender for 3D object animation.

Key features to be implemented:
- **AE-Style Timeline Interface**: Vertical layer stack on the left and horizontal time ruler / track view on the right, integrated natively into Blender's workspace.
- **Layer-Based Hierarchy**: 3D objects and items represented as stacked layers with expandable property groups: *Transform* (*Anchor Point, Position, Scale, Rotation, Opacity*) and those of the object's type (`core/groups.py`), on a rig one row for each bone with keyframes. Values and keyframes are always read from Blender's own data (`core/channels.py`), never stored a second time.
- **Keyframe Manipulation**: Diamond-shaped keyframes, in/out duration bars, playhead/CTI scrubbing, box selection, and dragging.
- **Anchor Point System**: Dedicated anchor point manipulation with automatic pivot/matrix compensation without breaking global world coordinates.
- **Integrated Graph Editor**: Toggleable curve view directly inside the timeline for selected keyframes with Bezier handle manipulation.

## 2. Architecture & Tech Stack
- **Target Platform**: Blender 5.x LTS only (no legacy 3.6/4.x backward-compatibility shims required).
- **UI Framework**: Native Blender `gpu` (2D shader pipeline) and `blf` (font rendering) modules via a draw handler of the timeline's own editor (`SpaceNodeEditor.draw_handler_add`, see `ui/editor.py`).
- **Interaction Model**: Python `Modal Operator` capturing mouse and keyboard events (click, drag, scrub, zoom, pan).
- **Core Engine**:
  - `addon_ae_timeline/`: Root add-on package.
    - `core/`: State management, time/frame conversion, anchor point math, keyframe mapping.
    - `ui/`: GPU 2D batching, primitives, fonts, layout, color palette.
    - `operators/`: Modal operator for timeline canvas and registration helpers.
    - `properties/`: Blender custom properties (`bpy.props`) for timeline settings.

## 3. Conventions & Rules
- **Commit Messages**: Conventional Commits are **mandatory** with a strict **scope** requirement:
  Format: `<type>(<scope>): <description>`
  Examples:
  - `feat(core): initialize add-on structure and registration`
  - `feat(ui): implement 2d gpu timeline canvas and playhead`
  - `fix(timeline): correct frame conversion math on high-dpi displays`
  - `docs(agents): update agent documentation and architecture roadmap`
  - The `<description>` **must be an imperative sentence** (command form), e.g. `add`, `fix`, `limit`, `remove`, `implement`. Do not use past tense (`added`) or noun phrases (`handle clamp`).
    - Good: `fix(graph): limit handle drag to the neighbouring keyframes`
    - Bad: `fix(graph): handle clamp fixed` / `fix(graph): handles limit`
  - Split commits per feature/fix so descriptions do not pile up in one commit.
- **Pull Requests**: never push directly to `main`. Use one branch and one pull request per feature/fix.
- **Code Cleanliness**:
  - Proper separation of concerns (UI drawing separated from business logic).
  - Safe GPU resource cleanup in draw handlers and modal operators.
- **Undo**: whatever changes data in the file ends with an undo step (`_undo_push`). Blender 5.1 and newer crash when they go back past new data that no step knows about.
- **Renders**: a render started from the window, an export or a bake calls the frame change handlers from its own thread, while the window goes on. What a handler changes there has to happen inside `window_stands_still()` (`core/render_pause.py`), and nothing there may touch the window (`changes_are_counted()`). Otherwise Blender crashes: 16 of 18 test renders did.
- **Other files**: an object can be linked from another file, or have a library override.
  - A layer is known by `obj.name_full`, and looked up with `find_object` or `find_objects`: a linked object can have the same name as another one.
  - Nothing may change what is linked (`is_locked`, `is_editable`, `can_animate`), not even our own settings: Blender takes many changes without an error, but does not save them, and overrides are saved as the difference to it.
  - A new property of `AETimelineObjectSettings` needs `override=_KEPT`, or it is lost for overrides when the file is opened again.
- **Speed**: a scene can have thousands of objects, and every mouse move can draw the timeline again.
  - Say `tag_editors()` when something has changed, and `redraw_editors()` when things are only at another place or lit up. What is not read again until something changes depends on it: `timeline_range`, `listed_layers(only_looking=True)` and which layers a new frame can show or hide.
  - A `LayerItem` reads what its row shows when it is asked. Nothing may read all layers for the few rows on screen.
  - Blender goes through the whole scene for a single `scene.objects[name]`: use `find_objects` for several.
  - Collect the boxes and lines of all rows in `Boxes` and draw them in one call.
  - Baked animations have a keyframe on every frame: never go through all keys of a curve for each of its keys, and draw only what is in view.
  - Never use `foreach_get` on the objects of a view layer: Blender crashes when the first one was just deleted.
- **UI Reference Rule**:
  - Whenever the user describes a new UI element or layout without attaching a reference screenshot, remind them to provide a UI reference image before implementing it.
