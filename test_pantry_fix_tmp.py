"""Test temporal: verifica el fix del endpoint POST /pantry con el payload problemático."""
import json
from app import create_app
from config import Config

app = create_app()
app.config['API_KEY'] = 'test-key'  # noqa - solo para el test

client = app.test_client()
headers = {'X-API-Key': 'test-key', 'Content-Type': 'application/json'}

# 1. Payload exacto que fallaba: {"unit":"kg","ingredient_id":15,"stock_actual":0}
resp = client.post('/api/v1/pantry', headers=headers,
                   data=json.dumps({"unit": "kg", "ingredient_id": 15, "stock_actual": 0}))
print('TEST 1 (stock_actual=0):', resp.status_code, resp.get_json())
assert resp.status_code == 200
data = resp.get_json()['data']
assert data['stock_actual'] == 0.0, f"Esperado 0.0, obtenido {data['stock_actual']}"

# 2. Formato documentado sigue funcionando (add)
resp = client.post('/api/v1/pantry', headers=headers,
                   data=json.dumps({"ingredient_id": 15, "quantity": 1, "operation": "add"}))
print('TEST 2 (add quantity=1):', resp.status_code, resp.get_json())
assert resp.status_code == 200
assert resp.get_json()['data']['stock_actual'] == 1.0

# 3. Llamada sin quantity -> ahora 400 con mensaje claro (antes era un no-op silencioso)
resp = client.post('/api/v1/pantry', headers=headers,
                   data=json.dumps({"ingredient_id": 15}))
print('TEST 3 (sin quantity):', resp.status_code, resp.get_json())
assert resp.status_code == 400

# 4. Restaurar estado previo: dejar Alitas de pollo a 0 como queria el usuario
resp = client.post('/api/v1/pantry', headers=headers,
                   data=json.dumps({"ingredient_id": 15, "stock_actual": 0}))
print('TEST 4 (restaurar a 0):', resp.status_code, resp.get_json())
assert resp.get_json()['data']['stock_actual'] == 0.0

print('\nTODOS LOS TESTS PASARON')
