import ast
import os
import re
import unittest

from dotenv import load_dotenv
from openai import OpenAI

from experiments.basic_merge.merge_experiment import ConflictAnalysis, analyze_conflict

MODEL = "gpt-6-luna"

RESOLVABLE_CASES = [
    (
        "discount and delivery fee",
        """def calculate_price(subtotal, discount=0, delivery_fee=0):
    price = subtotal
    shipping = 0
    return price + shipping""",
        """def calculate_price(subtotal, discount=0, delivery_fee=0):
    price = subtotal * (1 - discount)
    shipping = 0
    return price + shipping""",
        """def calculate_price(subtotal, discount=0, delivery_fee=0):
    price = subtotal
    shipping = delivery_fee
    return price + shipping""",
        ("subtotal * (1 - discount)", "delivery_fee"),
    ),
    (
        "clean two profile fields",
        """def make_profile(name, city):
    return {"name": name, "city": city}""",
        """def make_profile(name, city):
    return {"name": name.strip(), "city": city}""",
        """def make_profile(name, city):
    return {"name": name, "city": city.title()}""",
        ("name.strip()", "city.title()"),
    ),
    (
        "combine username validation rules",
        """def valid_username(username):
    return len(username) >= 3""",
        """def valid_username(username):
    return 3 <= len(username) <= 20""",
        """def valid_username(username):
    return len(username) >= 3 and username.isalnum()""",
        ("3 <= len(username) <= 20", "username.isalnum()"),
    ),
]


def parse_python(source):
    code_block = re.search(r"```(?:python)?\s*\n(.*?)```", source, re.DOTALL | re.IGNORECASE)
    code = code_block.group(1) if code_block else source
    return ast.parse(code.strip())


class MergeExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_dotenv(override=True)
        cls.client = OpenAI(api_key=os.getenv("OPENAI_API_KEY_DEV"))
        cls.addClassCleanup(cls.client.close)

    def assert_analysis(self, status, base, ours, theirs):
        analysis = analyze_conflict(self.client, MODEL, base, ours, theirs)
        self.assertIsInstance(analysis, ConflictAnalysis)
        self.assertTrue(analysis.explanation.strip())
        self.assertEqual(analysis.status, status, analysis.explanation)
        return analysis

    def test_resolvable_baselines(self):
        for name, base, ours, theirs, expected_expressions in RESOLVABLE_CASES:
            with self.subTest(case=name):
                analysis = self.assert_analysis("resolvable", base, ours, theirs)
                self.assertIsInstance(analysis.merged_code, str)
                self.assertTrue(analysis.merged_code.strip())
                self.assertEqual(analysis.options, [])

                function_name = ast.parse(base).body[0].name
                functions = {
                    node.name: node for node in parse_python(analysis.merged_code).body
                    if isinstance(node, ast.FunctionDef)
                }
                self.assertIn(function_name, functions)
                expressions = {
                    ast.unparse(node) for node in ast.walk(functions[function_name])
                    if isinstance(node, ast.expr)
                }
                for expression in expected_expressions:
                    self.assertIn(expression, expressions, analysis.merged_code)

    def test_ambiguous_text_color(self):
        analysis = self.assert_analysis(
            "ambiguous",
            'def text_color():\n    return "black"',
            'def text_color():\n    return "blue"',
            'def text_color():\n    return "red"',
        )
        self.assertIsNone(analysis.merged_code)
        self.assertGreaterEqual(len(analysis.options), 2)

        option_colors = []
        for option in analysis.options:
            self.assertTrue(option.description.strip())
            self.assertTrue(option.code.strip())
            option_colors.append({
                node.value.value for node in ast.walk(parse_python(option.code))
                if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant)
            })

        for color in ("blue", "red"):
            self.assertIn(color, analysis.explanation.lower())
            self.assertIn({color}, option_colors)

    def test_insufficient_context_normalize_standardize(self):
        analysis = self.assert_analysis(
            "insufficient_context",
            "def prepare_values(values):\n    return normalize(values)",
            "def prepare_values(values):\n    return normalize(values, clamp=True)",
            "def prepare_values(values):\n    return standardize(values)",
        )
        self.assertIsNone(analysis.merged_code)
        self.assertEqual(analysis.options, [])
        explanation = analysis.explanation.lower()
        self.assertRegex(explanation, r"\b(?:standardize|clamp)\b")
        self.assertRegex(
            explanation,
            r"\b(?:signatures?|contracts?|definitions?|implementations?|semantics|behavior|supports?|accepts?)\b",
        )
