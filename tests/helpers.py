from calorie_tracker_bot.domain import MealItem, MealItems, Per100g


def per100(cal, p=0.0, c=0.0, f=0.0, **extra):
    return Per100g(calories=cal, protein_g=p, carbs_g=c, fat_g=f, **extra)


def item(name="אורז", term="rice, white, cooked", grams=200.0, fallback=None, packaged=False, brand="", conf=0.9):
    return MealItem(
        name=name,
        search_term=term,
        grams=grams,
        is_packaged=packaged,
        brand=brand,
        confidence=conf,
        fallback_per_100g=fallback or per100(130, 2.7, 28, 0.3),
    )


def meal(*items, barcode="", name="ארוחה"):
    return MealItems(meal_name=name, meal_type="lunch", kosher_type="pareve", items=list(items), barcode=barcode)
