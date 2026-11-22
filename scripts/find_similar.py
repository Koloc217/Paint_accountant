"""Поиск максимально похожих красок в хранилищах и анализ шкалы восприятия (CIEDE2000).

Использование:
  python scripts/find_similar.py "Macragge Blue"           # поиск аналогов по названию краски
  python scripts/find_similar.py --hex "#1e3a5f"            # поиск аналогов по HEX-коду
  python scripts/find_similar.py --id 42                    # поиск аналогов по ID краски в каталоге
  python scripts/find_similar.py --twins                    # найти всех "двойников" и близкие пары в коллекции
  python scripts/find_similar.py --all --in-stock           # анализ шкалы восприятия для всех красок в наличии
  python scripts/find_similar.py --twins --export-md report.md  # экспорт отчёта в Markdown
"""

from __future__ import annotations

import argparse
import csv
import io
import math
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from paint_accountant.color_math import (  # noqa: E402
    PAINT_CATEGORIES,
    classify_paint_category,
    delta_e_76,
    delta_e_cie2000,
    hex_to_lab,
    perception_rating,
)


@dataclass
class StorageLocation:
    storage_id: int | None
    storage_name: str
    quantity: int
    at_hand: bool


@dataclass
class PaintItem:
    id: int
    name: str
    manufacturer: str
    code: str | None
    barcode: str | None
    hex: str
    lab: tuple[float, float, float]
    tags: list[str]
    category: str
    locations: list[StorageLocation]
    total_quantity: int

    @property
    def display_code(self) -> str:
        return f" ({self.code})" if self.code else ""

    @property
    def full_name(self) -> str:
        return f"{self.manufacturer} {self.name}{self.display_code}"

    @property
    def locations_str(self) -> str:
        if self.total_quantity == 0 or not self.locations:
            return "❌ Нет в наличии (0 шт.)"
        parts = []
        for loc in self.locations:
            icon = "✋ " if loc.at_hand else "📦 "
            parts.append(f"{icon}{loc.storage_name} ({loc.quantity} шт.)")
        return ", ".join(parts)


def load_paints_from_db(
    conn: sqlite3.Connection,
    in_stock_only: bool = False,
    storage_filter: str | None = None,
) -> list[PaintItem]:
    """Load all paints with valid HEX from SQLite, along with their locations and tags."""
    conn.row_factory = sqlite3.Row

    # 1. Fetch tags per paint
    tags_sql = """
        SELECT pt.paint_id, tn.name AS tag_name
        FROM paint_tag pt
        JOIN tag_name tn ON tn.tag_id = pt.tag_id AND tn.lang = 'ru'
    """
    paint_tags: dict[int, list[str]] = {}
    for r in conn.execute(tags_sql):
        paint_tags.setdefault(r["paint_id"], []).append(r["tag_name"])

    # 2. Fetch locations per paint
    loc_sql = """
        SELECT pl.paint_id, pl.storage_id, pl.quantity,
               COALESCE(sn.name, 'Без хранилища') AS storage_name,
               COALESCE(s.at_hand, 0) AS at_hand
        FROM paint_location pl
        LEFT JOIN storage s ON s.id = pl.storage_id
        LEFT JOIN storage_name sn ON sn.storage_id = pl.storage_id AND sn.lang = 'ru'
    """
    paint_locations: dict[int, list[StorageLocation]] = {}
    for r in conn.execute(loc_sql):
        paint_locations.setdefault(r["paint_id"], []).append(
            StorageLocation(
                storage_id=r["storage_id"],
                storage_name=r["storage_name"],
                quantity=r["quantity"],
                at_hand=bool(r["at_hand"]),
            )
        )

    # 3. Fetch paints
    paints_sql = """
        SELECT p.id, p.name, p.code, p.barcode, p.hex, m.name AS manufacturer
        FROM paint p
        JOIN manufacturer m ON m.id = p.manufacturer_id
        WHERE p.hex IS NOT NULL
        ORDER BY m.name, p.name
    """
    items: list[PaintItem] = []
    for r in conn.execute(paints_sql):
        hex_val = r["hex"]
        try:
            lab_val = hex_to_lab(hex_val)
        except Exception:
            continue

        pid = r["id"]
        locs = paint_locations.get(pid, [])
        total_qty = sum(loc.quantity for loc in locs)

        if in_stock_only and total_qty <= 0:
            continue

        if storage_filter:
            sf_lower = storage_filter.lower().strip()
            # Match storage by id or name
            match = False
            for loc in locs:
                if sf_lower == str(loc.storage_id) or sf_lower in loc.storage_name.lower():
                    match = True
                    break
            if not match:
                continue

        ptags = paint_tags.get(pid, [])
        cat = classify_paint_category(ptags)

        items.append(
            PaintItem(
                id=pid,
                name=r["name"],
                manufacturer=r["manufacturer"],
                code=r["code"],
                barcode=r["barcode"],
                hex=hex_val,
                lab=lab_val,
                tags=ptags,
                category=cat,
                locations=locs,
                total_quantity=total_qty,
            )
        )

    return items


@dataclass
class SimilarityMatch:
    paint: PaintItem
    delta_e: float
    delta_e_76: float
    perception: dict[str, Any]


def find_similar(
    target_lab: tuple[float, float, float],
    candidates: list[PaintItem],
    exclude_id: int | None = None,
    target_category: str | None = None,
    same_type: bool = True,
    max_delta_e: float = 100.0,
    top_n: int = 5,
    tag_filter: str | None = None,
) -> list[SimilarityMatch]:
    """Find top N similar paints for a given Lab color."""
    matches: list[SimilarityMatch] = []

    for paint in candidates:
        if exclude_id is not None and paint.id == exclude_id:
            continue

        # Exclude technical/varnish auxiliary products from color results
        if paint.category == "technical":
            continue

        # Enforce same type: metallic to metallic, base to base
        if same_type and target_category and paint.category != target_category:
            continue

        if tag_filter:
            tf_lower = tag_filter.lower().strip()
            if not any(tf_lower in t.lower() for t in paint.tags):
                continue

        de00 = delta_e_cie2000(target_lab, paint.lab)
        if de00 > max_delta_e:
            continue

        de76 = delta_e_76(target_lab, paint.lab)
        rating = perception_rating(de00, lang="ru")
        matches.append(
            SimilarityMatch(
                paint=paint,
                delta_e=de00,
                delta_e_76=de76,
                perception=rating,
            )
        )

    matches.sort(key=lambda m: m.delta_e)
    return matches[:top_n]


def print_single_search_result(
    target_name: str,
    target_hex: str,
    target_tags: list[str],
    target_locations: str | None,
    matches: list[SimilarityMatch],
) -> None:
    """Format and print similar paints for a single query."""
    print("=" * 80)
    print(f"🎨 ЦЕЛЬ: {target_name} ({target_hex})")
    if target_tags:
        print(f"   Теги: {', '.join(target_tags)}")
    if target_locations:
        print(f"   Текущая локация: {target_locations}")
    print("=" * 80)

    if not matches:
        print("Похожих красок в заданном диапазоне не найдено.")
        return

    print(f"Найдено близких аналогов: {len(matches)}\n")

    for i, m in enumerate(matches, 1):
        p = m.paint
        badge = f"[{m.perception['label']}]"
        tags_str = f" [{', '.join(p.tags)}]" if p.tags else ""
        print(f"{i:>2}. {badge:<20} ΔE₀₀ = {m.delta_e:4.2f} (CIE76: {m.delta_e_76:4.2f})")
        print(f"    Краска:  {p.full_name} {p.hex}{tags_str}")
        print(f"    Локация: {p.locations_str}")
        print(f"    Оценка:  {m.perception['desc']}")
        print("-" * 80)


def analyze_all_collection(
    paints: list[PaintItem],
    max_delta_e: float = 5.0,
    export_csv_path: Path | None = None,
    export_md_path: Path | None = None,
) -> None:
    """Analyze perception scale across ALL paints in the collection (find twins and closest pairs)."""
    print("=" * 80)
    print(f"📊 АНАЛИЗ ШКАЛЫ ВОСПРИЯТИЯ И ДВОЙНИКОВ ДЛЯ ВСЕЙ КОЛЛЕКЦИИ ({len(paints)} красок)")
    print("=" * 80)

    counts_by_rating: dict[str, int] = {
        "identical": 0,
        "ideal_match": 0,
        "very_close": 0,
        "similar": 0,
        "distant": 0,
        "different": 0,
    }

    closest_pairs: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()

    for p in paints:
        best_match: SimilarityMatch | None = None
        best_de = float("inf")

        for other in paints:
            if other.id == p.id:
                continue
            de = delta_e_cie2000(p.lab, other.lab)
            if de < best_de:
                best_de = de
                best_match = SimilarityMatch(
                    paint=other,
                    delta_e=de,
                    delta_e_76=delta_e_76(p.lab, other.lab),
                    perception=perception_rating(de, lang="ru"),
                )

        if best_match:
            rkey = best_match.perception["key"]
            counts_by_rating[rkey] = counts_by_rating.get(rkey, 0) + 1

            # Store unique unordered pairs for report
            pair_key = (min(p.id, best_match.paint.id), max(p.id, best_match.paint.id))
            if pair_key not in seen_pairs and best_match.delta_e <= max_delta_e:
                seen_pairs.add(pair_key)
                closest_pairs.append({
                    "p1": p,
                    "p2": best_match.paint,
                    "delta_e": best_match.delta_e,
                    "rating": best_match.perception["label"],
                    "rating_key": rkey,
                })

    closest_pairs.sort(key=lambda x: x["delta_e"])

    total = len(paints)
    print("\n📈 Распределение ближайших аналогов по шкале восприятия:")
    print(f"  • Идентично (ΔE < 1.0):          {counts_by_rating['identical']:>4} красок ({counts_by_rating['identical']/total*100:4.1f}%) — неразличимо глазом")
    print(f"  • Идеальная замена (1.0..2.5):   {counts_by_rating['ideal_match']:>4} красок ({counts_by_rating['ideal_match']/total*100:4.1f}%) — незаметно на миниатюре")
    print(f"  • Очень близко (2.5..5.0):       {counts_by_rating['very_close']:>4} красок ({counts_by_rating['very_close']/total*100:4.1f}%) — отличный аналог")
    print(f"  • Похожий оттенок (5.0..8.0):    {counts_by_rating['similar']:>4} красок ({counts_by_rating['similar']/total*100:4.1f}%) — легкая разница в тоне")
    print(f"  • Далекий оттенок (8.0..12.0):   {counts_by_rating['distant']:>4} красок ({counts_by_rating['distant']/total*100:4.1f}%)")
    print(f"  • Уникальные цвета (ΔE >= 12.0): {counts_by_rating['different']:>4} красок ({counts_by_rating['different']/total*100:4.1f}%) — нет аналогов в коллекции")
    print("-" * 80)

    print(f"\n👯 Найдено пар-близнецов / близких дубликатов (ΔE ≤ {max_delta_e}): {len(closest_pairs)}\n")

    for i, pair in enumerate(closest_pairs[:30], 1):
        p1: PaintItem = pair["p1"]
        p2: PaintItem = pair["p2"]
        de: float = pair["delta_e"]
        lbl: str = pair["rating"]

        print(f"{i:>2}. [{lbl}] ΔE₀₀ = {de:4.2f}")
        print(f"    Краска 1: {p1.full_name} {p1.hex} ➔ 📍 {p1.locations_str}")
        print(f"    Краска 2: {p2.full_name} {p2.hex} ➔ 📍 {p2.locations_str}")
        print()

    if len(closest_pairs) > 30:
        print(f"... и ещё {len(closest_pairs) - 30} пар (используйте --export-csv или --export-md для полного отчёта).")

    # Export to CSV
    if export_csv_path:
        with open(export_csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow([
                "ΔE00", "Шкала восприятия",
                "Краска 1 (Производитель)", "Краска 1 (Название)", "Краска 1 (Код)", "Краска 1 (HEX)", "Краска 1 (Хранилище)", "Краска 1 (Кол-во)",
                "Краска 2 (Производитель)", "Краска 2 (Название)", "Краска 2 (Код)", "Краска 2 (HEX)", "Краска 2 (Хранилище)", "Краска 2 (Кол-во)",
            ])
            for pair in closest_pairs:
                p1 = pair["p1"]
                p2 = pair["p2"]
                writer.writerow([
                    f"{pair['delta_e']:.2f}", pair["rating"],
                    p1.manufacturer, p1.name, p1.code or "", p1.hex, p1.locations_str, p1.total_quantity,
                    p2.manufacturer, p2.name, p2.code or "", p2.hex, p2.locations_str, p2.total_quantity,
                ])
        print(f"\n💾 Полный отчёт сохранён в CSV: {export_csv_path}")

    # Export to Markdown
    if export_md_path:
        with open(export_md_path, "w", encoding="utf-8") as f:
            f.write("# Отчёт о похожих красках и дубликатах в хранилищах\n\n")
            f.write(f"- Всего проанализировано красок: **{total}**\n")
            f.write(f"- Порог схожести для пар: **ΔE ≤ {max_delta_e}**\n")
            f.write(f"- Найдено пар-близнецов: **{len(closest_pairs)}**\n\n")
            f.write("## Распределение по шкале восприятия\n\n")
            f.write("| Шкала восприятия | ΔE₀₀ | Количество красок | Доля |\n")
            f.write("|---|---|---|---|\n")
            f.write(f"| Идентично | < 1.0 | {counts_by_rating['identical']} | {counts_by_rating['identical']/total*100:.1f}% |\n")
            f.write(f"| Идеальная замена | 1.0 – 2.5 | {counts_by_rating['ideal_match']} | {counts_by_rating['ideal_match']/total*100:.1f}% |\n")
            f.write(f"| Очень близко | 2.5 – 5.0 | {counts_by_rating['very_close']} | {counts_by_rating['very_close']/total*100:.1f}% |\n")
            f.write(f"| Похожий оттенок | 5.0 – 8.0 | {counts_by_rating['similar']} | {counts_by_rating['similar']/total*100:.1f}% |\n")
            f.write(f"| Далекий оттенок | 8.0 – 12.0 | {counts_by_rating['distant']} | {counts_by_rating['distant']/total*100:.1f}% |\n")
            f.write(f"| Уникальные цвета | ≥ 12.0 | {counts_by_rating['different']} | {counts_by_rating['different']/total*100:.1f}% |\n\n")

            f.write("## Пары похожих красок в хранилищах\n\n")
            f.write("| ΔE₀₀ | Оценка | Краска 1 | Где лежит (1) | Краска 2 | Где лежит (2) |\n")
            f.write("|---|---|---|---|---|---|\n")
            for pair in closest_pairs:
                p1 = pair["p1"]
                p2 = pair["p2"]
                f.write(f"| {pair['delta_e']:.2f} | {pair['rating']} | `{p1.hex}` {p1.full_name} | {p1.locations_str} | `{p2.hex}` {p2.full_name} | {p2.locations_str} |\n")
        print(f"💾 Полный отчёт сохранён в Markdown: {export_md_path}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Поиск максимально похожих красок в хранилищах и анализ шкалы восприятия цвета (CIEDE2000)."
    )
    parser.add_argument("query", nargs="?", help="Название краски, код или часть имени для поиска аналогов")
    parser.add_argument("--hex", help="Поиск похожих для конкретного цвета, например '#1e3a5f'")
    parser.add_argument("--id", type=int, help="Поиск похожих для краски с данным ID в базе")
    parser.add_argument(
        "--all", "--twins", action="store_true", dest="all_mode",
        help="Анализ всей коллекции: шкала восприятия для всех красок и поиск пар-близнецов"
    )
    parser.add_argument("--in-stock", action="store_true", help="Учитывать только краски, которые есть в наличии (quantity > 0)")
    parser.add_argument("--storage", help="Фильтр по хранилищу (ID или название)")
    parser.add_argument("--tag", help="Фильтр по тегу (например: 'Основа', 'Металлик')")
    parser.add_argument("--top", type=int, default=5, help="Сколько ближайших красок выводить (по умолчанию 5)")
    parser.add_argument("--any-type", action="store_true", help="Отключить фильтрацию по типу краски (искать металлики среди базы и наоборот)")
    parser.add_argument("--max-de", type=float, default=12.0, help="Максимальный порог ΔE (по умолчанию 12.0; для --twins рекомендуется 5.0)")
    parser.add_argument("--export-csv", type=Path, help="Путь для сохранения отчёта в CSV")
    parser.add_argument("--export-md", type=Path, help="Путь для сохранения отчёта в Markdown")
    parser.add_argument("--db", type=Path, default=PROJECT_ROOT / "data" / "paints.sqlite3", help="Путь к файлу SQLite базы")

    args = parser.parse_args()

    if not args.db.is_file():
        sys.exit(f"База данных не найдена: {args.db}")

    conn = sqlite3.connect(args.db)
    paints = load_paints_from_db(conn, in_stock_only=args.in_stock, storage_filter=args.storage)

    if not paints:
        sys.exit("В базе не найдено красок с заполненным цветом (HEX).")

    # Mode 1: All collection / Twins analysis
    if args.all_mode:
        threshold = args.max_de if args.max_de != 12.0 else 5.0
        analyze_all_collection(
            paints,
            max_delta_e=threshold,
            export_csv_path=args.export_csv,
            export_md_path=args.export_md,
        )
        return

    # Mode 2: Search by HEX
    if args.hex:
        try:
            target_lab = hex_to_lab(args.hex)
        except Exception as e:
            sys.exit(f"Ошибка в HEX-коде {args.hex!r}: {e}")
        matches = find_similar(
            target_lab,
            paints,
            max_delta_e=args.max_de,
            top_n=args.top,
            tag_filter=args.tag,
        )
        print_single_search_result(
            target_name=f"Цвет {args.hex}",
            target_hex=args.hex,
            target_tags=[],
            target_locations=None,
            matches=matches,
        )
        return

    # Mode 3: Search by ID
    if args.id:
        target = next((p for p in paints if p.id == args.id), None)
        if not target:
            sys.exit(f"Краска с ID {args.id} не найдена в базе (или у неё нет HEX).")
        if target.category == "technical":
            sys.exit(f"Краска '{target.full_name}' относится к категории '{target.category}' (лак/техническая/эффект). Поиск по цвету неприменим.")
        matches = find_similar(
            target.lab,
            paints,
            exclude_id=target.id,
            target_category=target.category,
            same_type=not args.any_type,
            max_delta_e=args.max_de,
            top_n=args.top,
            tag_filter=args.tag,
        )
        print_single_search_result(
            target_name=f"{target.full_name} [{PAINT_CATEGORIES.get(target.category, {}).get('ru', target.category)}]",
            target_hex=target.hex,
            target_tags=target.tags,
            target_locations=target.locations_str,
            matches=matches,
        )
        return

    # Mode 4: Search by Query string
    if args.query:
        q_lower = args.query.lower().strip()
        found = [
            p for p in paints
            if q_lower in p.name.lower() or (p.code and q_lower in p.code.lower()) or q_lower in p.full_name.lower()
        ]
        if not found:
            sys.exit(f"Краска по запросу '{args.query}' не найдена среди красок с известным HEX.")

        if len(found) > 1:
            print(f"По запросу '{args.query}' найдено несколько красок:")
            for p in found[:5]:
                print(f"  • ID {p.id:>3}: {p.full_name} ({p.hex})")
            target = found[0]
            print(f"\nПоказываем аналоги для первой совпавшей: {target.full_name} (ID {target.id})")
        else:
            target = found[0]

        if target.category == "technical":
            sys.exit(f"Краска '{target.full_name}' относится к категории '{target.category}' (лак/техническая/эффект). Поиск по цвету неприменим.")

        matches = find_similar(
            target.lab,
            paints,
            exclude_id=target.id,
            target_category=target.category,
            same_type=not args.any_type,
            max_delta_e=args.max_de,
            top_n=args.top,
            tag_filter=args.tag,
        )
        print_single_search_result(
            target_name=f"{target.full_name} [{PAINT_CATEGORIES.get(target.category, {}).get('ru', target.category)}]",
            target_hex=target.hex,
            target_tags=target.tags,
            target_locations=target.locations_str,
            matches=matches,
        )
        return

    # Default if no arguments given: show help and quick twins summary
    parser.print_help()
    print("\n" + "=" * 80)
    print("Пример быстрого запуска:")
    print("  python scripts/find_similar.py \"Black\"")
    print("  python scripts/find_similar.py --twins")


if __name__ == "__main__":
    main()
