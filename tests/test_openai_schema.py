import unittest

from calorie_tracker_bot.domain import DietPlan, FoodAnalysis
from calorie_tracker_bot.openai_service import _openai_strict_schema


class OpenAISchemaTests(unittest.TestCase):
    def test_strict_schema_sets_no_additional_properties(self):
        schema = _openai_strict_schema(DietPlan.model_json_schema())

        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(schema["properties"].keys()))

    def test_strict_schema_sanitizes_nested_objects(self):
        schema = _openai_strict_schema(FoodAnalysis.model_json_schema())
        defs = schema.get("$defs", {})

        for definition in defs.values():
            if definition.get("type") == "object" or "properties" in definition:
                self.assertFalse(definition["additionalProperties"])
                self.assertEqual(set(definition["required"]), set(definition["properties"].keys()))

        self.assertEqual(schema["properties"]["vitamins"]["type"], "array")
        self.assertEqual(schema["properties"]["minerals"]["type"], "array")
        self.assertEqual(schema["properties"]["source_metadata"]["$ref"], "#/$defs/SourceMetadata")

    def test_strict_schema_has_no_root_required_extras(self):
        schema = _openai_strict_schema(FoodAnalysis.model_json_schema())

        self.assertEqual(set(schema["required"]), set(schema["properties"].keys()))
        self.assertIn("vitamins", schema["properties"])
        self.assertIn("minerals", schema["properties"])
        self.assertIn("source_metadata", schema["properties"])


if __name__ == "__main__":
    unittest.main()


class NewSchemaTests(unittest.TestCase):
    def test_meal_items_schema_is_strict(self):
        from calorie_tracker_bot.domain import FreeTextIntent, MealItems

        for model in (MealItems, FreeTextIntent):
            schema = _openai_strict_schema(model.model_json_schema())
            self.assertFalse(schema["additionalProperties"])
            for definition in schema.get("$defs", {}).values():
                if "properties" in definition:
                    self.assertEqual(set(definition["required"]), set(definition["properties"]))
                    self.assertFalse(definition["additionalProperties"])
            text = str(schema)
            self.assertNotIn("'default'", text)
            self.assertNotIn("minimum", text)
