import ast
import re
import runpy
import unittest
from pathlib import Path


EXPERIMENT = (
    Path(__file__).resolve().parents[1]
    / "experiments"
    / "01_basic_merge"
    / "merge_experiment.py"
)

CASES = [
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
        """def calculate_price(subtotal, discount=0, delivery_fee=0):
    price = subtotal * (1 - discount)
    shipping = delivery_fee
    return price + shipping""",
    ),
    (
        "clean two profile fields",
        """def make_profile(name, city):
    return {"name": name, "city": city}""",
        """def make_profile(name, city):
    return {"name": name.strip(), "city": city}""",
        """def make_profile(name, city):
    return {"name": name, "city": city.title()}""",
        """def make_profile(name, city):
    return {"name": name.strip(), "city": city.title()}""",
    ),
    (
        "combine username validation rules",
        """def valid_username(username):
    return len(username) >= 3""",
        """def valid_username(username):
    return 3 <= len(username) <= 20""",
        """def valid_username(username):
    return len(username) >= 3 and username.isalnum()""",
        """def valid_username(username):
    return 3 <= len(username) <= 20 and username.isalnum()""",
    ),
]


def normalize_python(source):
    code_block = re.search(r"```(?:python)?\s*\n(.*?)```", source, re.DOTALL | re.IGNORECASE)
    code = code_block.group(1) if code_block else source
    return ast.unparse(ast.parse(code.strip()))


class MergeExperimentTests(unittest.TestCase):
    def test_merge_examples(self):
        merge_code = runpy.run_path(str(EXPERIMENT))["merge_code"]

        for name, base, ours, theirs, expected in CASES:
            with self.subTest(case=name):
                proposal = merge_code(base, ours, theirs)

                self.assertIsInstance(proposal, str)
                self.assertEqual(normalize_python(proposal), normalize_python(expected))
