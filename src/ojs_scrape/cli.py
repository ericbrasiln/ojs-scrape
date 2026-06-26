"""CLI para ojs-scrape."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from .exporters import to_bibtex, to_csv, to_json
from .filters import filter_by_author, filter_by_issue_ids, filter_by_publication_date_range
from .models import Article
from .oaipmh import OAIPMHClient, _normalize_oai_date
from .pdf import download_pdfs
from .toc import scrape_issue_toc

logger = logging.getLogger(__name__)

OUTPUT_EXTENSIONS = {
    "json": ".json",
    "csv": ".csv",
    "bibtex": ".bib",
}
KNOWN_OUTPUT_SUFFIXES = frozenset({".json", ".csv", ".bib", ".bibtex"})


def build_parser() -> argparse.ArgumentParser:
    """Cria o parser de argumentos da CLI."""
    parser = argparse.ArgumentParser(
        prog="ojs-scrape",
        description="Coleta de dados estruturados de periódicos OJS via OAI-PMH",
    )
    parser.add_argument("url", help="URL base do periódico OJS ou endpoint /oai")
    parser.add_argument("--from", dest="from_date", help="Data inicial (YYYY-MM-DD ou YYYY)")
    parser.add_argument("--until", dest="until_date", help="Data final (YYYY-MM-DD ou YYYY)")
    parser.add_argument(
        "--set",
        dest="set_specs",
        nargs="+",
        help="Sets OAI-PMH para filtrar (ex: afroasia:ART afroasia:DOS)",
    )
    parser.add_argument("--issues", nargs="+", help="IDs das edições (issue view IDs do OJS)")
    parser.add_argument("--author", help="Filtrar por nome de autor (substring)")
    parser.add_argument("--pdf", action="store_true", help="Baixar PDFs dos artigos")
    parser.add_argument("--pdf-dir", default="pdfs", help="Diretório para PDFs (default: pdfs/)")
    parser.add_argument(
        "--pdf-limit",
        type=int,
        help="Baixar no máximo N PDFs; útil para testar se o download funciona",
    )
    parser.add_argument(
        "--format",
        dest="output_formats",
        choices=["json", "csv", "bibtex"],
        nargs="+",
        default=["json"],
        help="Formato(s) de saída: json csv bibtex (default: json)",
    )
    parser.add_argument("-o", "--output", help="Nome base do arquivo de saída, sem extensão")
    parser.add_argument(
        "--delay",
        type=float,
        default=1.0,
        help="Delay mínimo entre requisições em segundos (default: 1.0)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Timeout de rede em segundos (default: 30.0)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Saída verbosa")
    parser.add_argument("-q", "--quiet", action="store_true", help="Saída mínima")
    parser.add_argument(
        "--no-verify-ssl",
        dest="no_verify_ssl",
        action="store_true",
        help="Desabilitar verificação de certificados SSL (para certificados expirados ou self-signed)",
    )
    return parser


def main(args: Sequence[str] | None = None) -> int:
    """Ponto de entrada da CLI."""
    parser = build_parser()
    opts = parser.parse_args(args)
    _configure_logging(verbose=opts.verbose, quiet=opts.quiet)

    from_date = _normalize_date(opts.from_date)
    until_date = _normalize_date(opts.until_date, is_until=True)

    with OAIPMHClient(
        opts.url,
        delay=opts.delay,
        timeout=opts.timeout,
        verify_ssl=not opts.no_verify_ssl,
    ) as client:
        journal = client.identify()
        logger.info("Repositório: %s", journal.repository_name)
        logger.info("OAI endpoint: %s", journal.oai_base_url)
        logger.info("Data mais antiga: %s", journal.earliest_datestamp)

        sets = client.list_sets()
        journal.sets = sets
        logger.info("Sets disponíveis: %s", len(sets))
        for oai_set in sets:
            logger.debug("  %s → %s", oai_set.spec, oai_set.name)

        articles = _collect_articles(
            client=client,
            from_date=from_date,
            until_date=None,
            set_specs=opts.set_specs,
        )

    if from_date or until_date:
        articles = filter_by_publication_date_range(
            articles,
            from_date=from_date,
            until_date=until_date,
        )
        logger.info("Após filtro por data de publicação: %s artigos", len(articles))

    if opts.issues:
        articles = _filter_by_issues(
            base_url=opts.url,
            issue_ids=opts.issues,
            articles=articles,
            timeout=opts.timeout,
        )

    if opts.author:
        articles = filter_by_author(articles, opts.author)
        logger.info("Após filtro por autor %r: %s artigos", opts.author, len(articles))

    if opts.pdf:
        downloaded = download_pdfs(
            articles, opts.pdf_dir, timeout=opts.timeout, limit=opts.pdf_limit
        )
        if opts.pdf_limit is not None:
            logger.info("PDFs baixados: %s/%s amostrados", len(downloaded), opts.pdf_limit)
        else:
            logger.info("PDFs baixados: %s", len(downloaded))

    output_paths = _export_outputs(articles, opts.output, opts.output_formats)
    exported_count = _active_article_count(articles)
    deleted_count = len(articles) - exported_count
    output_label = ", ".join(output_paths)
    if deleted_count:
        logger.info(
            "Saídas: %s (%s artigos exportados; %s registros deletados ignorados)",
            output_label,
            exported_count,
            deleted_count,
        )
    else:
        logger.info("Saídas: %s (%s artigos)", output_label, exported_count)
    return 0


def _collect_articles(
    client: OAIPMHClient,
    from_date: str | None,
    until_date: str | None,
    set_specs: Sequence[str] | None,
) -> list[Article]:
    if not set_specs:
        logger.info(
            "Coletando registros (from=%s, until=%s, set=todos)",
            from_date or "início",
            until_date or "agora",
        )
        articles = list(client.list_records(from_date=from_date, until_date=until_date))
        logger.info("Registros coletados: %s", len(articles))
        return articles

    articles_by_id: dict[str, Article] = {}
    for set_spec in set_specs:
        logger.info(
            "Coletando registros (from=%s, until=%s, set=%s)",
            from_date or "início",
            until_date or "agora",
            set_spec,
        )
        for article in client.list_records(
            from_date=from_date,
            until_date=until_date,
            set_spec=set_spec,
        ):
            articles_by_id[article.oai_identifier] = article

    articles = list(articles_by_id.values())
    logger.info("Registros coletados: %s", len(articles))
    return articles


def _filter_by_issues(
    base_url: str,
    issue_ids: Sequence[str],
    articles: Sequence[Article],
    timeout: float,
) -> list[Article]:
    issue_articles = {}
    base_url = base_url.rstrip("/").removesuffix("/oai")
    for issue_id in issue_ids:
        issue_url = f"{base_url}/issue/view/{issue_id}"
        logger.info("Scraping TOC da edição %s", issue_id)
        toc = scrape_issue_toc(issue_url, timeout=timeout)
        issue_articles.update(toc["articles"])

    filtered = filter_by_issue_ids(articles, issue_articles)
    logger.info("Após filtro por edições: %s artigos", len(filtered))
    return filtered


def _export(articles: Sequence[Article], output_path: str, output_format: str) -> None:
    if output_format == "json":
        to_json(articles, output_path)
    elif output_format == "csv":
        to_csv(articles, output_path)
    elif output_format == "bibtex":
        to_bibtex(articles, output_path)
    else:  # pragma: no cover — protegido por argparse choices
        raise ValueError(f"Formato de saída não suportado: {output_format}")


def _export_outputs(
    articles: Sequence[Article], output_base: str | None, output_formats: Sequence[str]
) -> list[str]:
    """Exporta artigos para todos os formatos solicitados."""
    output_paths = _resolve_output_paths(output_base, output_formats)
    for output_path, output_format in zip(output_paths, output_formats, strict=True):
        _export(articles, output_path, output_format)
    return output_paths


def _resolve_output_paths(output_base: str | None, output_formats: Sequence[str]) -> list[str]:
    """Resolve caminhos de saída a partir de um nome base sem extensão."""
    base = Path(output_base or "ojs_scrape_output")
    if base.suffix.lower() in KNOWN_OUTPUT_SUFFIXES:
        base = base.with_suffix("")

    paths = []
    for output_format in output_formats:
        try:
            extension = OUTPUT_EXTENSIONS[output_format]
        except KeyError as exc:  # pragma: no cover — protegido por argparse choices
            raise ValueError(f"Formato de saída não suportado: {output_format}") from exc
        paths.append(str(base.parent / f"{base.name}{extension}"))
    return paths


def _configure_logging(*, verbose: bool, quiet: bool) -> None:
    if quiet:
        level = logging.WARNING
    elif verbose:
        level = logging.DEBUG
    else:
        level = logging.INFO
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")


def _normalize_date(date_str: str | None, *, is_until: bool = False) -> str | None:
    """Converte YYYY para YYYY-01-01 ou YYYY-12-31.

    Delega para ``_normalize_oai_date`` do módulo ``oaipmh`` para evitar
    duplicação de lógica.
    """
    if date_str is None:
        return None
    return _normalize_oai_date(date_str, is_until=is_until)


def _active_article_count(articles: Sequence[Article]) -> int:
    """Conta registros que serão exportados, excluindo deletados no OAI-PMH."""
    return sum(1 for article in articles if not article.deleted)


if __name__ == "__main__":
    sys.exit(main())
