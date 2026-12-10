"""Pipeline ETL do bônus: lê o CSV de vinhos, limpa, valida e exporta o resumo por variedade.

Execute a partir da raiz do repositório:

    python -m lab.bonus_module.pipeline [--input CAMINHO_DO_CSV]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from lab.eda_module.analysis import missing_values_report, rating_stats_by_variety
from lab.pandas_module.transformations import clean_ratings, load_wines

LAB_DIR = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = LAB_DIR / "data" / "train_sample.csv"
OUTPUT_DIR = LAB_DIR / "outputs" / "bonus"
SUMMARY_CSV = OUTPUT_DIR / "summary.csv"
SUMMARY_MD = OUTPUT_DIR / "summary.md"
REQUIRED_COLUMNS = ["name", "region", "variety", "rating", "notes"]
UNKNOWN_VARIETY = "Unknown"


class PipelineError(Exception):
    """Falha de validação que interrompe o ETL sem exportar resultados."""


def read_input(input_path: Path) -> pd.DataFrame:
    """Lê o CSV de entrada e valida arquivo, colunas e conteúdo."""
    if not input_path.is_file():
        raise PipelineError(f"arquivo de entrada não encontrado: {input_path}")
    try:
        df = load_wines(str(input_path))
    except pd.errors.EmptyDataError as exc:
        raise PipelineError(f"o arquivo de entrada está vazio: {input_path}") from exc

    missing_columns = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing_columns:
        raise PipelineError(f"colunas ausentes na entrada: {', '.join(missing_columns)}")
    if df.empty:
        raise PipelineError("a entrada não possui registros.")
    return df


def fill_unknown_varieties(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove espaços de ``variety`` e preenche nulos/vazios com ``Unknown``.

    Retorna o DataFrame transformado (cópia) e a quantidade de linhas preenchidas.
    """
    result = df.copy()
    variety = result["variety"].astype("string").str.strip().fillna("")
    blank = variety.eq("")
    result["variety"] = variety.mask(blank, UNKNOWN_VARIETY).astype(str)
    return result, int(blank.sum())


def validate_transformed(df: pd.DataFrame) -> None:
    """Garante que os dados limpos podem ser agregados com segurança."""
    if df.empty:
        raise PipelineError("nenhum registro válido restou após a limpeza de ratings.")
    if not pd.api.types.is_numeric_dtype(df["rating"]):
        raise PipelineError("a coluna rating não é numérica após a limpeza.")
    if df["rating"].isna().any():
        raise PipelineError("a coluna rating ainda contém valores nulos.")
    if not np.isfinite(df["rating"].to_numpy(dtype=float)).all():
        raise PipelineError("a coluna rating contém valores infinitos após a limpeza.")
    if df["variety"].isna().any() or df["variety"].str.strip().eq("").any():
        raise PipelineError("a coluna variety contém valores nulos ou em branco.")


def build_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Agrega ``rating`` por variedade no contrato do bônus."""
    stats = rating_stats_by_variety(df).reset_index()
    summary = (
        stats.rename(columns={"count": "wine_count", "mean": "avg_rating"})[
            ["variety", "wine_count", "avg_rating"]
        ]
        .sort_values(["wine_count", "variety"], ascending=[False, True], kind="mergesort")
        .reset_index(drop=True)
    )
    return summary


def validate_summary(summary: pd.DataFrame, expected_records: int) -> None:
    """Confere a conservação das linhas, a unicidade das variedades e a finitude das médias."""
    if int(summary["wine_count"].sum()) != expected_records:
        raise PipelineError("a soma de wine_count não corresponde ao total de linhas limpas.")
    if summary["variety"].duplicated().any():
        raise PipelineError("há variedades repetidas no resumo.")
    if not np.isfinite(summary["avg_rating"].to_numpy(dtype=float)).all():
        raise PipelineError("há médias de rating não finitas no resumo.")


def _escape_markdown_cell(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(summary: pd.DataFrame, read_count: int, removed_count: int, unknown_count: int) -> str:
    """Gera o relatório Markdown com contagens e a tabela por variedade."""
    lines = [
        "# Resumo ETL — vinhos por variedade",
        "",
        f"- Linhas lidas: {read_count}",
        f"- Ratings removidos: {removed_count}",
        f"- Linhas com variedade preenchida como `{UNKNOWN_VARIETY}`: {unknown_count}",
        f"- Linhas no resumo: {int(summary['wine_count'].sum())}",
        "",
        "| variety | wine_count | avg_rating |",
        "| --- | ---: | ---: |",
    ]
    for row in summary.itertuples(index=False):
        lines.append(
            f"| {_escape_markdown_cell(row.variety)} | {row.wine_count} | {row.avg_rating:.2f} |"
        )
    return "\n".join(lines) + "\n"


def write_outputs(summary: pd.DataFrame, markdown: str) -> None:
    """Exporta CSV (sem arredondar médias) e Markdown para ``lab/outputs/bonus``."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    summary.to_csv(SUMMARY_CSV, index=False, encoding="utf-8", lineterminator="\n")
    SUMMARY_MD.write_text(markdown, encoding="utf-8")


def run_pipeline(input_path: Path) -> None:
    """Executa extração, transformação, validação e exportação do ETL."""
    # Remove saídas de execuções anteriores para que uma falha não deixe resultados antigos.
    for output in (SUMMARY_CSV, SUMMARY_MD):
        output.unlink(missing_ok=True)

    raw = read_input(input_path)
    print(f"Linhas lidas: {len(raw)}")
    print("Nulos antes da transformação:")
    print(missing_values_report(raw).to_string())

    rated = clean_ratings(raw)
    removed_count = len(raw) - len(rated)
    print(f"Ratings removidos: {removed_count}")

    transformed, unknown_count = fill_unknown_varieties(rated)
    print(f"Variedades preenchidas com {UNKNOWN_VARIETY}: {unknown_count}")
    validate_transformed(transformed)
    print("Nulos após a transformação:")
    print(missing_values_report(transformed).to_string())

    summary = build_summary(transformed)
    validate_summary(summary, expected_records=len(transformed))

    markdown = render_markdown(summary, len(raw), removed_count, unknown_count)
    write_outputs(summary, markdown)
    print(f"Resultado exportado para {OUTPUT_DIR}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ETL do bônus: resumo de vinhos por variedade.")
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="CSV de entrada (padrão: lab/data/train_sample.csv).",
    )
    args = parser.parse_args(argv)
    try:
        run_pipeline(args.input)
    except PipelineError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
