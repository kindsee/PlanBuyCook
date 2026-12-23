"""Test temporal: filtro ?meal= en GET /calendar (API para agentes IA)."""
import json
from unittest.mock import MagicMock

import api as api_mod
from flask import Flask

app = Flask(__name__)
app.register_blueprint(api_mod.api_bp)

# Stub DB layer
day = MagicMock()
day.date.isoformat.return_value = '2026-12-23'
meal = MagicMock()
meal.meal_type = 'lunch'
meal.confirmed = True
meal.special_type = None
md = MagicMock()
md.id, md.dish_id, md.portions, md.batch_id, md.percentage = 82, 17, 1, None, None
md.dish.name = 'Pavo a la plancha'
meal.meal_dishes = [md]
day.meals = [meal]

api_mod.Day.query.filter_by = staticmethod(lambda **kw: MagicMock(first=lambda: day))
api_mod.require_api_key = lambda f: f

client = app.test_client()

r1 = client.get('/calendar?days=1&meal=lunch')
print('CASE meal=lunch   ->', r1.status_code, json.dumps(r1.get_json(), ensure_ascii=False))

r2 = client.get('/calendar?days=1&meal=almuerzo')
print('CASE meal=almuerzo->', r2.status_code, json.dumps(r2.get_json(), ensure_ascii=False))

r3 = client.get('/calendar?days=1')
print('CASE sin meal     ->', r3.status_code, 'meals keys:',
      list(r3.get_json()['data'][0]['meals'].keys()))

r4 = client.get('/calendar?days=1&meal=brunch')
print('CASE meal invalido->', r4.status_code, json.dumps(r4.get_json(), ensure_ascii=False))

api_mod.Day.query.filter_by = staticmethod(lambda **kw: MagicMock(first=lambda: None))
r5 = client.get('/calendar?days=1&meal=dinner')
print('CASE dia sin datos->', r5.status_code, json.dumps(r5.get_json(), ensure_ascii=False))
