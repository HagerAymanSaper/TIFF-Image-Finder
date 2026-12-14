# TIFF Image Finder

A Windows desktop application for finding exact and visually similar **TIFF/TIF** images by comparing image content instead of filenames.

The application is written in Python with a Tkinter interface. The `.pyw` version opens without a Command Prompt window when launched by double-clicking it.

## Features

- **Exact image matching:** compares decoded RGB pixels using SHA-256. It can identify the same pixel image even if the filename, TIFF metadata, or compression differs. Dimensions must also match.
- **Visual similarity matching:** compares perceptual hashes and color histograms to find resized images and other visually similar versions.
- **Repeat / crop detection (optional):** with OpenCV installed and the option enabled, it can look for a design repeated or tiled inside a larger image, or a repeat/crop inside another image. This is slower than ordinary visual matching.
- **Live results:** each match appears in the results table as soon as it is found; the scan continues in the background.
- **Thumbnail previews:** view a small preview, match type, similarity score, dimensions, filename, and full path.
- **Parallel scanning:** uses multiple worker threads to process TIFF files while the folder walker continues discovering files.
- **Folder-name filter:** search only inside folders whose names contain a word or phrase, such as `عاطف`. Matching is case-insensitive and includes basic Arabic normalization for alef forms, ya, diacritics, and tatweel.
- **Optional filename filter:** also include TIFF files whose own filenames contain the search term.
- **Matching-folder preview:** list folders that match the folder-name filter before starting a scan.
- **Open results:** double-click a result to open the image; right-click for image/folder actions.
- **CSV export:** export the match list, scores, dimensions, filenames, and full paths.

## Supported files and limitations

- Scans `.tif` and `.tiff` files only.
- For multi-page TIFF files, the application analyzes the **first page/frame**.
- Exact pixel matching requires the same dimensions and decoded RGB pixel values.
- Visual similarity is an approximate score, not a probability that two images are identical. Adjust the threshold to control how many results appear.
- Cropped, rotated, recolored, or substantially edited images may not be found by ordinary visual matching. The optional OpenCV repeat/crop mode is intended for repeated/tiled designs and certain crop relationships; it is slower and is not guaranteed to detect every edit.
- Files that cannot be opened are skipped and counted as unreadable.
- The app does not rename, move, edit, or delete source images.

## Requirements

- Windows 10/11
- Python 3.9 or newer (64-bit recommended)
- Required Python packages:
  - Pillow
  - ImageHash
  - NumPy
- Optional package:
  - `opencv-python` — enables repeat / tiled / crop detection

## Installation

### 1. Install Python

Download Python for Windows from:

https://www.python.org/downloads/windows/

During installation, enable **Add python.exe to PATH**.

### 2. Install the required packages

Open Command Prompt (`Windows + R` → `cmd`) and run:

```cmd
python -m pip install --upgrade Pillow ImageHash numpy
```

Optional: install OpenCV to enable repeat / tiled / crop detection:

```cmd
python -m pip install --upgrade opencv-python
```

You can also use the application's **Install OpenCV now…** button if OpenCV is not installed. The button installs OpenCV into the Python environment currently running the application.

## Run the application

### Recommended: `.pyw` version

Double-click `tiff_image_finder.pyw` in File Explorer. It opens the graphical application without showing a Command Prompt window.

If Windows asks which application should open the file, choose the Python launcher/interpreter. You can also run it from Command Prompt:

```cmd
pythonw tiff_image_finder.pyw
```

To run with visible error output for troubleshooting:

```cmd
python tiff_image_finder.pyw
```

## How to use

1. Click **Choose reference TIFF…** and select the image you want to find.
2. Click **Add folder…** and select one or more folders to search. Subfolders are included.
3. (Optional) In **Only folders whose name contains**, enter a term such as `عاطف`. Only TIFF files inside matching folders under the selected search roots are scanned. Multiple terms can be separated by commas; any term can match.
4. (Optional) Enable **also match file names** to include TIFF files whose own filenames contain the term.
5. (Optional) Click **Show matching folders…** to preview which folders match the entered term. Double-click a folder in that list to open it.
6. Set the **Visual similarity threshold**. The default is 65%. A lower threshold returns more possible matches; a higher threshold is stricter.
7. Choose whether to enable **Also find repeated / tiled / cropped versions of the design**. This option requires OpenCV and can make scanning considerably slower.
8. Click **Scan TIFF files**.
9. Results appear in the table while scanning continues. Double-click a result to open it. Right-click for additional actions.
10. Click **Export CSV…** to save the results.

### Reference-file option

By default, the selected reference image can appear in the results as **Reference file** if it is inside one of the selected search folders. Enable **Hide the reference file itself from results** to exclude it.

## Tips for large image archives

- Start with a smaller folder to confirm that the reference and filters are correct.
- Add only the parent folders that need to be searched.
- Use the folder-name filter (for example, `عاطف`) to reduce the number of TIFF files processed.
- Keep repeat / crop detection disabled when you need a faster first pass. Enable it for a second pass when searching for repeated or tiled fabric designs.
- A lower visual threshold may produce more false positives; inspect the thumbnails and open the original files to verify.
- Searching a network drive can be slower than searching a local SSD. Network speed, TIFF dimensions, compression, and the number of files all affect scan time.

## How matching works

1. **Exact pixels:** the application decodes the first TIFF page into RGB pixels and calculates a SHA-256 digest that includes image dimensions.
2. **Visual match:** if exact pixels do not match, it calculates a perceptual hash and normalized RGB color histograms. The combined score weights perceptual structure at 75% and color histogram similarity at 25%.
3. **Repeat / crop match:** when OpenCV is available and the option is enabled, the application uses grayscale template matching at multiple scales and positions to look for repeated design areas.

The visual score is a ranking aid. It should not be interpreted as a calibrated confidence percentage.

## Troubleshooting

### `python` is not recognized

Reinstall Python and enable **Add python.exe to PATH**, then close and reopen Command Prompt. Test with:

```cmd
python --version
```

### Missing module error

Install the required packages again:

```cmd
python -m pip install --upgrade Pillow ImageHash numpy
```

### Repeat / crop option is disabled

Install OpenCV:

```cmd
python -m pip install --upgrade opencv-python
```

Then restart the application, or use **Install OpenCV now…** inside the app.

### No TIFF files found with a folder filter

- Check spelling of the folder name.
- Click **Show matching folders…** to see which folders match.
- Confirm that the selected search roots contain the folders.
- Clear the filter to search all TIFF files beneath the selected roots.

### Scan is taking a long time

- Reduce the number of selected search folders.
- Use the folder-name filter to narrow the scan.
- Disable repeat / crop detection for the initial scan.
- Consider scanning local copies instead of a network drive.

## Privacy and file safety

The application processes files on the computer and does not upload images to an online service. It reads the selected TIFF files to compare them. It does not alter or delete the original images.


