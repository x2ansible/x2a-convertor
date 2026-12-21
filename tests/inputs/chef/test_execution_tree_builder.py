"""Tests for Chef execution tree builder."""

from src.inputs.chef.execution_tree_builder import ExecutionTreeBuilder
from src.inputs.chef.models import (
    RecipeAnalysisResult,
    RecipeExecutionAnalysis,
    StructuredAnalysis,
)
from src.inputs.chef.path_resolver import ChefPathResolver


def _make_recipe(file_path: str, **kwargs) -> RecipeAnalysisResult:
    return RecipeAnalysisResult(
        file_path=file_path,
        analysis=RecipeExecutionAnalysis(**kwargs),
    )


class TestLibraryFunctionNodes:
    def test_function_references_become_nodes(self):
        reference = (
            "parsed_token = fetch_and_parse_token('https://dummyjson.com/docs/auth')"
        )
        analysis = StructuredAnalysis(
            recipes=[
                _make_recipe(
                    "cookbooks/app/recipes/default.rb", function_references=[reference]
                )
            ]
        )
        builder = ExecutionTreeBuilder(analysis, ChefPathResolver(), [])
        root = builder.build_tree("cookbooks/app/recipes/default.rb")
        labels = [child.format_label() for child in root.children]
        assert f"[library_function] {reference}" in labels

    def test_no_function_references_no_nodes(self):
        analysis = StructuredAnalysis(
            recipes=[_make_recipe("cookbooks/app/recipes/default.rb")]
        )
        builder = ExecutionTreeBuilder(analysis, ChefPathResolver(), [])
        root = builder.build_tree("cookbooks/app/recipes/default.rb")
        labels = [child.format_label() for child in root.children]
        assert not any("[library_function]" in label for label in labels)
