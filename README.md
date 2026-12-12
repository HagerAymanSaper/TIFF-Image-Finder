# TIFF Image Finder

A Python desktop application for finding visually similar TIFF images across large image archives.

TIFF Image Finder helps designers, textile professionals, and image archivists locate matching images, fabric patterns, repeated designs, and similar visual elements without manually opening thousands of files.

## Features

- **Reference Image Search** – Select a TIFF image as the reference for your search.
- **Visual Similarity Detection** – Find images that visually resemble the selected reference.
- **Repeat Detection** – Detect repeated patterns and matching image strips using OpenCV.
- **Live Search Results** – Display matching images as soon as they are discovered, while scanning continues.
- **Multiple Folder Support** – Search across multiple selected directories.
- **Recursive Scanning** – Automatically scan subfolders.
- **Adjustable Similarity Threshold** – Control the matching sensitivity.
- **Image Preview** – View discovered matching images.
- **Open Original Images** – Double-click a result to open its original TIFF file.
- **Background Scanning** – Keep the interface responsive during large searches.
- **Progress Tracking** – Monitor scanning progress and the number of matches found.

## How It Works

1. Choose a reference TIFF image.
2. Add one or more folders containing TIFF files.
3. Set the desired similarity threshold.
4. Start scanning.
5. View matching images immediately as they are discovered.
6. Double-click any result to open the original image.

## Requirements

- Windows 10 or Windows 11
- Python 3.10 or newer
- OpenCV
- Pillow
- NumPy

## Installation

Clone the repository:

```bash
git clone https://github.com/YOUR-USERNAME/tiff-image-finder.git
```

Navigate to the project folder:

```bash
cd tiff-image-finder
```

Install the required packages:

```bash
python -m pip install numpy pillow opencv-python
```

## Run the Application

```bash
python tiff_image_finder.py
```

## OpenCV Setup

OpenCV is required for repeat detection.

The application includes an option to install OpenCV directly from its interface when the dependency is missing.

You can also install it manually:

```bash
python -m pip install opencv-python
```

Verify the installation:

```bash
python -c "import cv2; print(cv2.__version__)"
```

## Similarity Settings

The similarity threshold controls how closely an image must match the reference.

Suggested starting points:

| Similarity | Use |
|---|---|
| 65% | Broader visual similarity search |
| 75% | More selective matching |
| 80% | Stricter matching |
| 85% | Very selective matching |

Actual results depend on image content and the matching algorithm.

## Supported Files

- TIFF
- TIF

## Main Use Cases

- Textile and fabric pattern identification.
- Finding repeated fabric designs.
- Searching large TIFF image collections.
- Locating similar prints and patterns.
- Organizing textile design archives.
- Finding duplicate or visually similar images.

## Performance

The application is designed for large image collections, with background scanning and incremental result updates.

Performance depends on image resolution, archive size, storage speed, and available system memory.

## Platform

Windows 10 / Windows 11

## License

MIT License (if you choose to distribute this project under MIT).

## Author

Developed to simplify visual image searching and textile pattern identification across large TIFF archives.

---

**TIFF Image Finder – Find similar images faster.**
