"""再開時に Step 1 の入力・設定と、再利用する中間生成物を照合する。"""

import hashlib
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile


def digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def sources(args):
    # PNG 検査と PMTiles 化では GDAL を必要としない。
    import mlit_input
    from design_rainfall import CSV_PATH
    from inspect_inputs import list_inputs

    root = Path(args.src_dir).resolve()
    if args.mlit_file:
        paths = mlit_input.select_files(root, args.mlit_file)
        meta = mlit_input.metadata_path(root, paths[0])
        if meta:
            paths.append(meta)
    else:
        paths = [Path(p) for p in list_inputs(root, args.pattern)]
    files = set(paths)
    # 同名の SHP でも属性・座標系・文字コードだけが変わることがある。
    shapes = {}
    for path in paths:
        if path.suffix.lower() == ".shp":
            shapes.setdefault(path.parent, set()).add(path.stem.lower())
    for folder, stems in shapes.items():
        files.update(p for p in folder.iterdir() if p.stem.lower() in stems
                     and p.suffix.lower() in (".dbf", ".shx", ".prj", ".cpg"))
    if args.rankdef:
        files.add(Path(args.rankdef))
    if any(args.forcing or []):
        files.add(CSV_PATH)
    return {str(p): digest(p) for p in sorted(files)}


def artifacts(root, step, mlit=False):
    if step == 1:
        names = ["inspect/inputs.json"]
        if mlit:
            names.append("inspect/mlit.gpkg")
    elif step == 2:
        names = ["work/prepared.gpkg"]
    elif step == 3:
        names = ["work/value.tif", "work/value_hires.tif"]
    elif step == 4:
        names = [p.relative_to(root).as_posix() for p in (root / "tiles").rglob("*.png")]
    else:
        names = ["tiles/tiles.json"]
        if (root / "tiles/legend.json").is_file():
            names.append("tiles/legend.json")
    return {name: digest(root / name) for name in names}


def save(path, state):
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(state, tmp, ensure_ascii=False, indent=2)
    Path(tmp.name).replace(path)


def check_files(root, steps, step):
    if not steps.get(str(step)):
        raise ValueError(f"Step {step} が未完了です。Step {step} から実行してください")
    if step in (4, 5):
        kind = "PNG" if step == 4 else "メタデータ"
        try:
            actual = artifacts(root, step)
        except OSError as exc:
            raise ValueError(f"{kind} を読めません。Step {step} から実行してください。{exc}") from exc
        expected = steps[str(step)]
        if actual != expected:
            changed = next(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
            raise ValueError(f"{root.name}: {changed} が生成時と異なります。Step {step} から実行してください")
        return
    for name, expected in steps[str(step)].items():
        path = root / name
        if not path.is_file() or digest(path) != expected:
            raise ValueError(f"{name} が生成時と異なります。Step {step} から実行してください")


def check_output(folder):
    """Step 5 の後に混入・欠落したファイルも検出する。単独の XYZ には記録がない。"""
    folder = Path(folder).resolve()
    path = folder.parent / "inspect/pipeline.json"
    if folder.name == "tiles" and path.is_file():
        steps = json.loads(path.read_text(encoding="utf-8"))["steps"]
        check_files(folder.parent, steps, 4)
        check_files(folder.parent, steps, 5)


def can_resume(root, steps):
    # ready の後だけ中断した PNG を引き継ぐ。完了後は欠落分の補充も許す。
    if "4" not in steps:
        return False
    previous = steps["4"]
    if previous is not None:
        current = artifacts(root, 4)
        return all(previous.get(name) == value for name, value in current.items())
    # GDAL の --resume は書き込み途中の壊れたファイルもスキップする。
    from PIL import Image

    for path in (root / "tiles").rglob("*.png"):
        try:
            with Image.open(path) as image:
                if image.format != "PNG" or image.size != (256, 256):
                    return False
                image.verify()
        except (OSError, SyntaxError):
            return False
    return True


def update(action, step, makevalid, tile_format, resume, args):
    from osgeo import gdal

    path = Path(args.outdir) / "pipeline.json"
    root = path.parent.parent
    settings = dict(vars(args), makevalid=makevalid, tile_format=tile_format,
                    gdal=gdal.VersionInfo("RELEASE_NAME"))
    if action == "start" and step == 1:
        save(path, {"settings": settings, "sources": sources(args), "steps": {}})
        return

    state = json.loads(path.read_text(encoding="utf-8"))
    steps = state["steps"]
    if state["settings"] != settings:
        changed = [k for k, v in settings.items() if state["settings"].get(k) != v]
        raise ValueError(f"設定が入力検査時と異なります。{', '.join(changed)}。Step 1 から実行してください")
    if action == "start" or step in (1, 2):
        try:
            current = sources(args)
        except (ValueError, OSError) as exc:
            raise ValueError(f"原典または凡例を確認し、Step 1 から実行してください。{exc}") from exc
        old = state["sources"]
        if current != old:
            changed = next(k for k in current.keys() | old.keys() if old.get(k) != current.get(k))
            raise ValueError(f"原典または凡例が入力検査時と異なります。{changed}。Step 1 から実行してください")

    if action == "start":
        for previous in range(1, step):
            if not steps.get(str(previous)):
                raise ValueError(f"Step {previous} が未完了です。Step {previous} から実行してください")
        check_files(root, steps, 1)
        if step == 3:
            check_files(root, steps, 2)
        if step >= 4:
            check_files(root, steps, 3)
        if step == 5:
            check_files(root, steps, 4)
        if step == 4:
            reuse = resume == "true" and can_resume(root, steps)
            if resume == "true" and not reuse:
                print("引き継げる同一条件の PNG がないため全タイルを作り直します", file=sys.stderr)
            print("resume" if reuse else "fresh")
        # 再生成中や失敗後に、以前の下流工程を完了済みと扱わない。
        state["steps"] = {k: v for k, v in steps.items() if int(k) < step}
    elif action == "ready" and step == 4:
        steps["4"] = None
    elif action == "finish" and 1 <= step <= 5:
        steps[str(step)] = artifacts(root, step, args.mlit_file)
    else:
        raise ValueError(f"不明な操作です。{action} {step}")
    save(path, state)


if __name__ == "__main__":
    from inspect_inputs import parse_args

    action, step, makevalid, tile_format, resume, *inspection = sys.argv[1:]
    try:
        update(action, int(step), makevalid, tile_format, resume, parse_args(inspection))
    except (OSError, json.JSONDecodeError, KeyError) as exc:
        raise SystemExit(f"再開用の記録と入力を確認し、Step 1 から実行してください。{exc}") from exc
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
