# DSTS Unified - Digimon Time Stranger Blender Tools

A Blender add-on for importing and exporting `.geom` models and `.anim` animations from **Digimon Story Time Stranger**.

![Blender](https://img.shields.io/badge/Blender-4.5_LTS-orange?logo=blender)

## Features

### Model Import/Export (.geom)
- Full skeleton/armature support
- Meshes with materials and textures
- Vertex attributes: positions, normals, UVs (up to 3 layers), vertex colors, tangents
- UV seams and split corner attributes preserved on export
- Bone weights (up to 4 influences per vertex)
- Perspective camera import with matching camera animation preview
- Custom image folder selection during import
- **Import textures**: Supports `.img`, `.dds`, and `.png` formats
- **Export textures**: As `.img` (DDS) or `.png`

### Animation Import/Export (.anim)
- Import single or multiple animations
- Auto-import animations matching the geom filename
- Export single NLA track or batch export all tracks
- Rotation, position, and scale keyframes
- Editable float channels for material and effect animation

### Quality of Life
- **Export All**: One-click export of geom, textures, and all animations
- Custom shader node system for material data preservation
- Automatic mesh triangulation for tangent calculation
- Smart vertex group limiting (keeps top 4 bone influences)

## Installation

1. Download `DSTS_Unified.zip` from the repository.
2. In Blender, open **Edit → Preferences → Add-ons**.
3. Open the menu in the top right, choose **Install from Disk**, and select the ZIP.
4. Enable **DSTS Unified (Digimon Time Stranger)**.

## Usage

### Importing

**File → Import → DSTS**

| Option | Description |
|--------|-------------|
| **DSTS Geom** | Import a `.geom` model file |
| **DSTS Animation** | Import `.anim` file(s) to an existing armature |

Each imported animation gets a muted NLA track. Unmute a track in Blender's NLA Editor to preview it.

#### Previewing native cameras

Import a camera `.geom` with its matching `.anim` in the same folder. Select the camera object in the imported collection and press **Ctrl+Numpad 0** in the 3D Viewport to make it the active camera. Unmute its armature's NLA track to play the shot.

#### Editing animation float channels

In the Graph Editor, look for **DSTS Float Channels** in the imported action. Each curve animates an armature object custom property named `DSTS Float Channel <index>`. When the model's `.geom` declares the target, the property tooltip identifies its material and uniform component.

Model export preserves each imported material animation binding and updates its material hash if the Blender material was renamed. If Blender asks for the source model, reimport its original `.geom` to recover the bindings. Effects such as UV-offset blinking still need Blender shader wiring for preview.

#### Geom Import Options
- **Custom Images Folder**: Enable to select a custom folder for textures instead of the default `<geom_folder>/images/`

### Exporting

**File → Export → DSTS**

| Option | Description |
|--------|-------------|
| **DSTS Export All** | Export geom + nlst + textures + all animations |
| **DSTS Geom Only** | Export the `.geom` and `.nlst` files, plus optional textures |
| **DSTS Animation (Single)** | Export a single NLA track |
| **DSTS Animations (All)** | Batch export all NLA tracks |

Use one action strip per NLA track when exporting animations. Imported tracks can be exported while muted.

#### Export Options
- **Collection**: Select which collection to export (must have been imported with this addon)
- **Export Textures**: Enable/disable texture export
- **Export as PNG**: Export textures as `.png` instead of `.img` (DDS)

## File Structure

When exporting, the addon creates:
```
output_folder/
├── model.geom          # 3D model data
├── model.nlst          # Name list file
├── images/
│   ├── texture1.img    # Textures (or .png if selected)
│   └── texture2.img
├── animation1.anim     # Animation files
└── animation2.anim
```

## Requirements

- Model import, model export, and **Export All** require **Blender 4.5 LTS on 64-bit Windows**. The bundled model codec uses Python 3.11.
- Standalone animation import and export were tested in **Blender 4.5.17 LTS** and **Blender 5.1.2** on Windows. Blender includes the required `numpy` package.

## Known Limitations

- Maximum 4 bone influences per vertex (additional influences are automatically reduced to top 4 by weight)
- Meshes with n-gons are automatically triangulated for tangent calculation
- Camera `.geom` files support camera preview. Use standalone `.anim` export for camera animation edits and keep the original camera `.geom`.

## Credits

- **Nymic_Razor** - Original geom format research
- **Pherakki** - Animation format research
- **Romstarr** - Base DSTS format 
- Combined and maintained by the community

## License

The bundled Blunger and ExBiP code includes [Pherakki's MIT license notice](DSTS_Unified/external/LICENSE).

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit your changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request
