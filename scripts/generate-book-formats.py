#!/usr/bin/env python3
"""
generate-book-formats.py

Generates EPUB and PDF files for a given book markdown (.md) file using
Pandoc and Tectonic, with embedded Tamil fonts, preserved hardline breaks,
and auto-generated Table of Contents (depth 2 or 3).

Usage:
    python3 scripts/generate-book-formats.py [options] <book.md> [book2.md ...]
    ./scripts/generate-book-formats.py [options] <book.md>

Examples:
    python3 scripts/generate-book-formats.py src/content/books/AP001-thirukkural.md
    python3 scripts/generate-book-formats.py --format pdf src/content/books/AP002-aathichudi.md
    python3 scripts/generate-book-formats.py --output-dir dist/downloads --all
"""

import argparse
import base64
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
FONTS_DIR = os.path.join(SCRIPT_DIR, "fonts")
ASSETS_DIR = os.path.join(SCRIPT_DIR, "assets")

NOTO_TAMIL_RELEASE_ZIPS = {
    "NotoSerifTamil": "https://github.com/notofonts/tamil/releases/download/NotoSerifTamil-v2.004/NotoSerifTamil-v2.004.zip",
    "NotoSansTamil": "https://github.com/notofonts/tamil/releases/download/NotoSansTamil-v2.004/NotoSansTamil-v2.004.zip",
}

REQUIRED_FONTS = [
    "NotoSerifTamil-Regular.ttf",
    "NotoSerifTamil-Bold.ttf",
    "NotoSansTamil-Regular.ttf",
    "NotoSansTamil-Bold.ttf",
]


EXPORT_FONTS = {
    "tst-tamil": ("TSTTamil.otf", None, "TSTTamil-OFL.txt"),
    "noto-sans": ("NotoSansTamil-Regular.ttf", "NotoSansTamil-Bold.ttf", "NotoTamil-OFL.txt"),
}
DEFAULT_FONT_ID = "noto-sans"
DEFAULT_EXPORT_FONT = EXPORT_FONTS[DEFAULT_FONT_ID]
PUBLIC_FONTS = Path(SCRIPT_DIR).parent / "public" / "fonts"
COVER_LOGO = os.path.join(ASSETS_DIR, "cover-logo.png")


def check_dependencies(target_format: str) -> None:
    """Verify that the tools for the requested output formats are available."""
    missing = []
    if not shutil.which("pandoc"):
        missing.append("pandoc")
    if not shutil.which("tectonic"):
        missing.append("tectonic")
    if target_format != "pdf" and not shutil.which("pdftoppm"):
        missing.append("pdftoppm (Poppler)")

    if missing:
        print(f"Error: Required tool(s) not found in PATH: {', '.join(missing)}", file=sys.stderr)
        print("Please install them before running this script:", file=sys.stderr)
        print("  macOS (Homebrew): brew install pandoc tectonic poppler", file=sys.stderr)
        print("  Ubuntu/Debian:    sudo apt install pandoc poppler-utils && curl --proto '=https' --tlsv1.2 -fsSL https://drop-sh.fullyjustified.net |sh", file=sys.stderr)
        sys.exit(1)


def ensure_tamil_fonts(target_fonts_dir: str = FONTS_DIR) -> Dict[str, str]:
    """
    Ensures Tamil font files are available in the fonts directory.
    If missing or subset-only, downloads the full Noto Tamil fonts with bilingual
    (Tamil + Latin/English) support from the official notofonts repository.
    """
    import zipfile
    import io

    os.makedirs(target_fonts_dir, exist_ok=True)

    # Check if all required fonts exist and are the full builds (>100KB with Latin)
    needs_serif = not (
        os.path.exists(os.path.join(target_fonts_dir, "NotoSerifTamil-Regular.ttf"))
        and os.path.getsize(os.path.join(target_fonts_dir, "NotoSerifTamil-Regular.ttf")) > 100_000
        and os.path.exists(os.path.join(target_fonts_dir, "NotoSerifTamil-Bold.ttf"))
        and os.path.getsize(os.path.join(target_fonts_dir, "NotoSerifTamil-Bold.ttf")) > 100_000
    )

    needs_sans = not (
        os.path.exists(os.path.join(target_fonts_dir, "NotoSansTamil-Regular.ttf"))
        and os.path.getsize(os.path.join(target_fonts_dir, "NotoSansTamil-Regular.ttf")) > 100_000
        and os.path.exists(os.path.join(target_fonts_dir, "NotoSansTamil-Bold.ttf"))
        and os.path.getsize(os.path.join(target_fonts_dir, "NotoSansTamil-Bold.ttf")) > 100_000
    )

    for family, needed in [("NotoSerifTamil", needs_serif), ("NotoSansTamil", needs_sans)]:
        if needed:
            zip_url = NOTO_TAMIL_RELEASE_ZIPS[family]
            print(f"Downloading full {family} package (bilingual Tamil + Latin)...")
            try:
                req = urllib.request.Request(zip_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req) as resp:
                    zip_data = resp.read()
                with zipfile.ZipFile(io.BytesIO(zip_data)) as z:
                    for member in z.namelist():
                        basename = os.path.basename(member)
                        if member.startswith(f"{family}/full/ttf/") and basename in REQUIRED_FONTS:
                            dest_path = os.path.join(target_fonts_dir, basename)
                            with z.open(member) as src_fp, open(dest_path, "wb") as dst_fp:
                                dst_fp.write(src_fp.read())
                            print(f"  ✓ Installed {basename}")
            except Exception as exc:
                print(f"Warning: Failed to download full {family}: {exc}", file=sys.stderr)

    font_paths = {
        font_name: os.path.join(target_fonts_dir, font_name)
        for font_name in REQUIRED_FONTS
        if os.path.exists(os.path.join(target_fonts_dir, font_name))
    }
    return font_paths


def parse_frontmatter(content: str) -> Tuple[Dict[str, str], str]:
    """
    Extracts YAML frontmatter from markdown content.
    Returns (metadata_dict, body_content).
    """
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", content, re.DOTALL)
    if not match:
        return {}, content

    yaml_block, body = match.group(1), match.group(2)
    metadata: Dict[str, str] = {}
    current_key = None

    for line in yaml_block.splitlines():
        # Match top-level key: value
        key_match = re.match(r"^([a-zA-Z0-9_-]+)\s*:\s*(.*)$", line)
        if key_match:
            current_key = key_match.group(1).strip()
            val = key_match.group(2).strip()
            # Strip surrounding quotes if present
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                val = val[1:-1]
            val = val.replace("\\n", "\n")
            metadata[current_key] = val
        elif current_key and line.startswith("  "):
            # Multi-line string continuation
            metadata[current_key] += "\n" + line.strip()

    return metadata, body


def is_verse_heading(title: str) -> bool:
    """
    Checks if an h3 heading represents a numeric verse/pasuram or line number
    rather than a distinct thematic subsection.
    """
    clean = re.sub(r"\s*\{#[^}]+\}", "", title).strip()
    if re.match(r"^\d+$", clean):
        return True
    if re.match(r"^(?:குறள்|பாசுரம்|கண்ணி|பாடல்|வரி|அடி|verse|no\.?)\s*\d+", clean, re.IGNORECASE):
        return True
    return False


def determine_toc_depth(body: str, override_depth: Optional[int] = None) -> int:
    """
    Determines whether Table of Contents depth should be 2 or 3 based on the contents.
    - If override_depth is provided, uses it.
    - If non-verse level 3 headings exist, returns 3.
    - Otherwise returns 2.
    """
    if override_depth in (2, 3):
        return override_depth

    h3s = re.findall(r"^### (?!#)(.*)", body, re.MULTILINE)
    if not h3s:
        return 2

    non_verse_h3s = [h for h in h3s if not is_verse_heading(h)]
    # If more than 50% of h3s are descriptive section names (e.g. Acts, Scenes, Subsections)
    if len(non_verse_h3s) > 0 and len(non_verse_h3s) >= len(h3s) * 0.5:
        return 3

    return 2


def render_epub_cover(pdf_path: str, image_path: str) -> None:
    """Render the branded PDF cover as a standalone RGB JPEG for EPUB readers."""
    subprocess.run([
        "pdftoppm", "-jpeg", "-jpegopt", "quality=92", "-f", "1", "-l", "1",
        "-scale-to-x", "1600", "-scale-to-y", "-1", "-singlefile",
        pdf_path, str(Path(image_path).with_suffix("")),
    ], check=True)


def build_epub(
    input_file: str,
    output_file: str,
    toc_depth: int,
    fonts_dir: str,
    epub_css: str,
    cover_image: Optional[str] = None,
    contributors: str = "",
    verbose: bool = False,
    font_id: Optional[str] = None,
) -> bool:
    """Generates an EPUB3 file using Pandoc with embedded Tamil fonts and contributors on title page."""
    font_files = REQUIRED_FONTS
    if font_id:
        regular, bold, _ = EXPORT_FONTS[font_id]
        font_files = [name for name in (regular, bold) if name]
        css = Path(epub_css).read_text(encoding="utf-8")
        if Path(epub_css).resolve() == Path(ASSETS_DIR, "epub.css").resolve():
            css = re.sub(r"@font-face\s*\{[^}]*\}", "", css)
        for weight, name in [(400, regular), (700, bold)]:
            if name:
                css += (
                    f'\n@font-face {{ font-family: "Export Tamil"; font-weight: {weight}; '
                    f'src: url("../fonts/{name}"); unicode-range: U+0B80-0BFF; }}'
                )
        css += '\nbody, h1, h2, h3, h4, h5, h6, .contributors-title { font-family: "Export Tamil", serif; }\n'
        if font_id == "tst-tamil":
            css += 'body { font-variant-ligatures: historical-ligatures; }\n.contributors-title { letter-spacing: normal; }\n'
        epub_css = os.path.join(os.path.dirname(output_file), "export-font.css")
        Path(epub_css).write_text(css, encoding="utf-8")
    font_files = [os.path.join(fonts_dir, name) for name in font_files]

    epub_template = os.path.join(ASSETS_DIR, "epub3.html")

    cmd = [
        "pandoc",
        input_file,
        "-f", "markdown-blank_before_header+hard_line_breaks",
        "-t", "epub3",
        "--toc",
        f"--toc-depth={toc_depth}",
        "-M", "toc-title=பொருளடக்கம்",
        "-M", "lang=ta",
        f"--css={epub_css}",
    ]

    if os.path.exists(epub_template):
        cmd.append(f"--template={epub_template}")

    has_cover = cover_image is not None and os.path.exists(cover_image)
    if has_cover:
        cmd.append(f"--epub-cover-image={cover_image}")
        cmd.extend(["-M", "has-rendered-cover=true"])
        if not contributors:
            cmd.append("--epub-title-page=false")

    meta_yaml_path = None
    try:
        meta_dict = {}
        if contributors:
            meta_dict["contributors"] = contributors

        logo_path = COVER_LOGO

        if not has_cover and os.path.exists(logo_path):
            with open(logo_path, "rb") as fp:
                logo_b64 = base64.b64encode(fp.read()).decode("ascii")
            meta_dict["logo_data_uri"] = f"data:image/png;base64,{logo_b64}"

        if meta_dict:
            meta_fd, meta_yaml_path = tempfile.mkstemp(suffix=".yaml", prefix="epub_meta_")
            with os.fdopen(meta_fd, "w", encoding="utf-8") as fp:
                for k, v in meta_dict.items():
                    if "\n" in str(v):
                        indented = "\n".join(("  " + line.strip()) if line.strip() else "" for line in str(v).splitlines())
                        fp.write(f"{k}: |\n{indented}\n")
                    else:
                        fp.write(f"{k}: \"{v}\"\n")
            cmd.append(f"--metadata-file={meta_yaml_path}")

        for f in font_files:
            if os.path.exists(f):
                cmd.append(f"--epub-embed-font={f}")

        cmd.extend(["-o", output_file])

        if verbose:
            print(f"Running Pandoc (EPUB): {' '.join(cmd)}")

        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(f"Error building EPUB for {input_file}:", file=sys.stderr)
            print(res.stderr, file=sys.stderr)
            return False

        license_name = (EXPORT_FONTS[font_id] if font_id else DEFAULT_EXPORT_FONT)[2]
        license_path = PUBLIC_FONTS / license_name
        if license_path.is_file():
            with ZipFile(output_file, "a", compression=ZIP_DEFLATED) as epub:
                epub.write(license_path, f"META-INF/{license_name}")
        return True
    finally:
        if meta_yaml_path and os.path.exists(meta_yaml_path):
            try:
                os.remove(meta_yaml_path)
            except OSError:
                pass


def build_pdf(
    input_file: str,
    output_file: str,
    toc_depth: int,
    fonts_dir: str,
    temp_dir: str,
    cover_logo_path: Optional[str] = None,
    contributors: str = "",
    verbose: bool = False,
    font_id: Optional[str] = None,
    epub_cover_only: bool = False,
) -> bool:
    """Generates a PDF file using Pandoc with Tectonic engine and contributors on first page."""
    norm_fonts_dir = os.path.abspath(fonts_dir) + "/"
    header_tex_path = os.path.join(temp_dir, "tectonic_header.tex")
    latex_template = os.path.join(ASSETS_DIR, "document.tex")

    # Check if bundled fonts are available, otherwise use system fallback
    has_bundled_fonts = all(
        os.path.exists(os.path.join(fonts_dir, f))
        for f in ["NotoSerifTamil-Regular.ttf", "NotoSansTamil-Regular.ttf"]
    )

    tamil_transition_tex = r"""\XeTeXinterchartokenstate=1
\newXeTeXintercharclass\tamilcharclass
\count255="0B80
\loop\ifnum\count255<"0C00
  \XeTeXcharclass\count255=\tamilcharclass
  \advance\count255 by 1
\repeat
\XeTeXcharclass"200C=\tamilcharclass
\XeTeXcharclass"200D=\tamilcharclass
\XeTeXinterchartoks 0 \tamilcharclass = {\tamilfont}
\XeTeXinterchartoks 4095 \tamilcharclass = {\tamilfont}
\XeTeXinterchartoks \tamilcharclass 0 = {\fontfamily{\rmdefault}\selectfont}
\XeTeXinterchartoks \tamilcharclass 4095 = {\fontfamily{\rmdefault}\selectfont}
"""

    if font_id:
        regular, bold, _ = EXPORT_FONTS[font_id]
        options = [f"Path = {{{norm_fonts_dir}}}", "Script = Tamil", "Language = Tamil"]
        if bold:
            options.append(f"BoldFont = {bold}")
        else:
            options.append("AutoFakeBold = 1.5")
        if font_id == "tst-tamil":
            options.append("RawFeature = {+hlig}")
        font_options = ", ".join(options)
        font_config = (
            f"\\newfontfamily\\tamilfont[{font_options}]{{{regular}}}\n"
            + tamil_transition_tex
        )
    elif has_bundled_fonts:
        font_config = f"""\\newfontfamily\\tamilfont[
  Path = {{{norm_fonts_dir}}},
  BoldFont = NotoSerifTamil-Bold.ttf,
  Script = Tamil,
  Language = Tamil
]{{NotoSerifTamil-Regular.ttf}}
{tamil_transition_tex}"""
    else:
        # System font fallback
        font_config = f"""\\newfontfamily\\tamilfont[Script = Tamil, Language = Tamil]{{Tamil Sangam MN}}
{tamil_transition_tex}"""

    header_tex = f"""\\usepackage{{fontspec}}
{font_config}
\\usepackage{{geometry}}
\\geometry{{
  a4paper,
  top=2.5cm,
  bottom=2.5cm,
  left=2.5cm,
  right=2.5cm
}}
\\usepackage{{setspace}}
\\setstretch{{1.25}}
\\usepackage{{hyperref}}
\\hypersetup{{
  colorlinks=true,
  linkcolor=black,
  urlcolor=blue,
  citecolor=black,
  pdfborder={{0 0 0}},
  pdflang={{ta}}
}}
\\raggedbottom
\\widowpenalty=10000
\\clubpenalty=10000
"""

    with open(header_tex_path, "w", encoding="utf-8") as fp:
        fp.write(header_tex)

    cmd = [
        "pandoc",
        input_file,
        "-f", "markdown-blank_before_header+hard_line_breaks",
        "--pdf-engine=tectonic",
        "--toc",
        f"--toc-depth={toc_depth}",
        "-M", "toc-title=பொருளடக்கம்",
        "-H", header_tex_path,
    ]

    if epub_cover_only:
        cmd.extend(["-M", "epub-cover-only=true"])
    if os.path.exists(latex_template):
        cmd.append(f"--template={latex_template}")

    meta_dict = {}
    if contributors:
        meta_dict["contributors"] = contributors

    repo_root = os.path.dirname(SCRIPT_DIR)
    logo_path = os.path.join(repo_root, "public", "arivupezhai-logo.png")
    if not os.path.exists(logo_path):
        alt_path = os.path.abspath("public/arivupezhai-logo.png")
        if os.path.exists(alt_path):
            logo_path = alt_path

    if cover_logo_path and os.path.exists(cover_logo_path):
        meta_dict["cover_logo_path"] = cover_logo_path

    if meta_dict:
        meta_yaml_path = os.path.join(temp_dir, "meta_pdf.yaml")
        with open(meta_yaml_path, "w", encoding="utf-8") as fp:
            for k, v in meta_dict.items():
                if "\n" in str(v):
                    indented = "\n".join(("  " + line.strip()) if line.strip() else "" for line in str(v).splitlines())
                    fp.write(f"{k}: |\n{indented}\n")
                else:
                    fp.write(f"{k}: \"{v}\"\n")
        cmd.append(f"--metadata-file={meta_yaml_path}")

    cmd.extend(["-o", output_file])

    if verbose:
        print(f"Running Pandoc (PDF via Tectonic): {' '.join(cmd)}")

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"Error building PDF for {input_file}:", file=sys.stderr)
        print(res.stderr, file=sys.stderr)
        return False

    return True


def format_size(num_bytes: int) -> str:
    """Formats file size into human-readable string."""
    for unit in ["B", "KB", "MB", "GB"]:
        if num_bytes < 1024.0:
            return f"{num_bytes:3.1f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f} TB"


def process_book(
    book_path: str,
    output_dir: str,
    target_format: str,
    toc_depth_override: Optional[int],
    fonts_dir: str,
    epub_css: str,
    verbose: bool = False,
    font_id: str = DEFAULT_FONT_ID,
    suffix_font: bool = False,
) -> Dict[str, Optional[str]]:
    """Processes a single book markdown file and produces EPUB and/or PDF."""
    if not os.path.isfile(book_path):
        print(f"Error: File not found: {book_path}", file=sys.stderr)
        return {"epub": None, "pdf": None}

    with open(book_path, "r", encoding="utf-8", errors="ignore") as fp:
        raw_content = fp.read()

    # Legacy transcriptions can contain invisible controls that XeTeX and XML reject.
    clean_content = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw_content)
    meta, body = parse_frontmatter(clean_content)
    title = meta.get("title", os.path.splitext(os.path.basename(book_path))[0])
    author = meta.get("author", "Unknown")
    slug = meta.get("slug") or meta.get("id", "")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        print(f"Error: {book_path} needs a valid book slug.", file=sys.stderr)
        return {"epub": None, "pdf": None}
    contributors = meta.get("contributors") or meta.get("acknowledgement") or ""

    toc_depth = determine_toc_depth(body, toc_depth_override)

    print(f"\n========================================================")
    print(f"Book:         {title} ({author})")
    print(f"Source:       {book_path}")
    print(f"TOC:          Depth {toc_depth} (auto-detected: {toc_depth_override is None})")
    if contributors:
        contrib_preview = contributors.replace("\n", " ").strip()
        if len(contrib_preview) > 60:
            contrib_preview = contrib_preview[:57] + "..."
        print(f"Contributors: {contrib_preview}")
    print(f"Output:       {output_dir}/")
    if font_id:
        print(f"Font:         {font_id}")
    print(f"========================================================")

    os.makedirs(output_dir, exist_ok=True)
    variant_name = f"{slug}-{font_id}" if suffix_font else slug

    results = {"epub": None, "pdf": None}

    with tempfile.TemporaryDirectory() as temp_dir:
        logo_path = COVER_LOGO
        input_file = book_path
        if clean_content != raw_content:
            input_file = os.path.join(temp_dir, os.path.basename(book_path))
            Path(input_file).write_text(clean_content, encoding="utf-8")
        epub_out = os.path.join(temp_dir, f"{variant_name}.epub")
        pdf_out = os.path.join(temp_dir, f"{variant_name}.pdf")
        has_cover = os.path.isfile(logo_path)
        cover_logo = logo_path if has_cover else None

        if target_format in ("all", "pdf"):
            print("→ Generating PDF (Tectonic)...")
            if build_pdf(
                input_file=input_file,
                output_file=pdf_out,
                toc_depth=toc_depth,
                fonts_dir=fonts_dir,
                temp_dir=temp_dir,
                cover_logo_path=cover_logo,
                contributors=contributors,
                verbose=verbose,
                font_id=font_id,
            ):
                destination = os.path.join(output_dir, os.path.basename(pdf_out))
                shutil.move(pdf_out, destination)
                results["pdf"] = destination
                print(f"  ✓ PDF created: {destination} ({format_size(os.path.getsize(destination))})")

        if target_format in ("all", "epub"):
            print("→ Generating EPUB...")
            cover_image = None
            if has_cover:
                frontmatter = clean_content[:-len(body)] if body else clean_content
                cover_source = os.path.join(temp_dir, "cover.md")
                Path(cover_source).write_text(frontmatter, encoding="utf-8")
                cover_pdf = os.path.join(temp_dir, "cover.pdf")
                if not build_pdf(
                    input_file=cover_source,
                    output_file=cover_pdf,
                    toc_depth=toc_depth,
                    fonts_dir=fonts_dir,
                    temp_dir=temp_dir,
                    cover_logo_path=cover_logo,
                    verbose=verbose,
                    font_id=font_id,
                    epub_cover_only=True,
                ):
                    return results
                cover_image = os.path.join(temp_dir, f"{slug}-cover.jpg")
                try:
                    render_epub_cover(cover_pdf, cover_image)
                except subprocess.CalledProcessError as exc:
                    print(f"Error rendering EPUB cover for {book_path}: {exc}", file=sys.stderr)
                    return results
            if build_epub(
                input_file=input_file,
                output_file=epub_out,
                toc_depth=toc_depth,
                fonts_dir=fonts_dir,
                epub_css=epub_css,
                cover_image=cover_image,
                contributors=contributors,
                verbose=verbose,
                font_id=font_id,
            ):
                destination = os.path.join(output_dir, os.path.basename(epub_out))
                shutil.move(epub_out, destination)
                results["epub"] = destination
                print(f"  ✓ EPUB created: {destination} ({format_size(os.path.getsize(destination))})")

    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate EPUB and PDF files for Tamil book markdown files with embedded fonts and auto-TOC."
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Path to book markdown file(s) (e.g. src/content/books/AP001-thirukkural.md)"
    )
    parser.add_argument(
        "-o", "--output-dir",
        default="public/downloads",
        help="Directory to save generated EPUB and PDF files (default: 'public/downloads')"
    )
    parser.add_argument(
        "-f", "--format",
        choices=["all", "epub", "pdf"],
        default="all",
        help="Format(s) to generate (default: all)"
    )
    parser.add_argument(
        "--toc-depth",
        choices=["auto", "2", "3"],
        default="auto",
        help="Table of contents depth (default: auto, detects 2 or 3)"
    )
    parser.add_argument(
        "--fonts-dir",
        default=FONTS_DIR,
        help=f"Directory containing Tamil TTF fonts (default: {FONTS_DIR})"
    )
    parser.add_argument(
        "--css",
        default=os.path.join(ASSETS_DIR, "epub.css"),
        help="Custom CSS file for EPUB styling"
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all Markdown and text books found in src/content/books/"
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose output from Pandoc and Tectonic"
    )

    parser.add_argument("--font", choices=["all", *EXPORT_FONTS], default=DEFAULT_FONT_ID,
                        help="Tamil font to embed (default: noto-sans). 'all' appends font IDs to filenames.")
    parser.add_argument("--jobs", type=int, default=1,
                        help="Number of book editions to generate concurrently (default: 1)")

    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")

    check_dependencies(args.format)
    ensure_tamil_fonts(args.fonts_dir)

    target_files = []
    if args.all:
        target_files = sorted([*glob.glob("src/content/books/*.md"), *glob.glob("src/content/books/*.txt")])
        if not target_files:
            print("No books found in src/content/books/", file=sys.stderr)
            sys.exit(1)
    elif args.files:
        for pattern in args.files:
            matched = glob.glob(pattern)
            if matched:
                target_files.extend(matched)
            else:
                target_files.append(pattern)
    else:
        parser.print_help()
        sys.exit(0)

    toc_depth_val = None
    if args.toc_depth in ("2", "3"):
        toc_depth_val = int(args.toc_depth)

    fonts = list(EXPORT_FONTS) if args.font == "all" else [args.font]
    jobs = [(file_path, font_id) for file_path in target_files for font_id in fonts]
    formats = ("epub", "pdf") if args.format == "all" else (args.format,)

    for font_id in filter(None, fonts):
        regular, bold, _ = EXPORT_FONTS[font_id]
        for name in filter(None, (regular, bold)):
            if not os.path.isfile(os.path.join(args.fonts_dir, name)):
                parser.error(f"Missing font file: {name}")

    def generate(item):
        file_path, font_id = item
        result = process_book(
            book_path=file_path,
            output_dir=args.output_dir,
            target_format=args.format,
            toc_depth_override=toc_depth_val,
            fonts_dir=args.fonts_dir,
            epub_css=args.css,
            verbose=args.verbose,
            font_id=font_id,
            suffix_font=args.font == "all",
        )
        return all(result[fmt] for fmt in formats)

    print(f"Starting format generation for {len(jobs)} book edition(s)...")
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        generated_count = sum(pool.map(generate, jobs))
    print(f"Finished: Successfully generated formats for {generated_count}/{len(jobs)} book editions.")
    print(f"Output files stored in: {os.path.abspath(args.output_dir)}")
    if generated_count != len(jobs):
        sys.exit(1)
    print("========================================================")


if __name__ == "__main__":
    main()
