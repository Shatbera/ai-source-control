from tree_sitter import Language, Parser
from tree_sitter_c_sharp import language


CSHARP_LANGUAGE = Language(language())


def extract_csharp_symbols(source: str, *, include_qualified: bool = False) -> list[tuple[str, str]]:
    source_bytes = source.encode("utf-8")
    root = Parser(CSHARP_LANGUAGE).parse(source_bytes).root_node
    if root.has_error:
        return []

    symbols = []
    pending = [(root, ())]
    while pending:
        node, scope = pending.pop()
        is_symbol = node.type in ("class_declaration", "method_declaration")
        is_scope = include_qualified and node.type in (
            "namespace_declaration", "file_scoped_namespace_declaration", "class_declaration",
            "struct_declaration", "interface_declaration", "record_declaration",
        )
        if is_symbol or is_scope:
            name = node.child_by_field_name("name")
            if name is not None:
                identifier = source_bytes[name.start_byte:name.end_byte].decode("utf-8")
                if is_symbol:
                    declaration = source_bytes[node.start_byte:node.end_byte].decode("utf-8")
                    symbols.append((identifier, declaration))
                    for start in range(len(scope)):
                        qualified = ".".join((*scope[start:], identifier))
                        symbols.append((qualified, declaration))
                if is_scope:
                    scope += tuple(part.strip() for part in identifier.split("."))
        pending.extend((child, scope) for child in reversed(node.named_children))
    return symbols
