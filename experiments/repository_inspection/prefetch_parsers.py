"""Prepare the local parser cache during project setup."""

import tree_sitter_language_pack as pack

from experiments.repository_inspection.tag_symbols import TAG_LANGUAGES


def main() -> None:
    languages = sorted(set(TAG_LANGUAGES.values()))
    parsers = pack.pack_with_config()
    parsers.prefetch(languages)
    for language in languages:
        parsers.language_cache_only(language)
    print("Cached parsers:", ", ".join(languages))


if __name__ == "__main__":
    main()
