# API REST para IA — PlanBuyCook

API REST bajo `/api/v1` diseñada para que una IA (o cualquier integración externa) pueda:

- Consultar platos, ingredientes y stock del almacén
- Crear ingredientes y platos
- Planificar comidas en el calendario
- Generar listas de compra
- Registrar compras realizadas (añadir al stock)

## Autenticación

Todos los endpoints requieren el header `X-API-Key` con la clave configurada en `.env`:

```
API_KEY=tu_clave_secreta
```

Genera una clave segura con:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Si `API_KEY` está vacía o no definida, la API responde `503` (desactivada por seguridad).

Ejemplo:

```bash
curl -H "X-API-Key: tu_clave" http://localhost:5001/api/v1/status
```

## Formato de respuesta

Todas las respuestas son JSON con el formato:

```json
{"ok": true, "data": { ... }}
```

En caso de error:

```json
{"ok": false, "error": "mensaje descriptivo"}
```

Códigos de estado habituales: `200` OK, `201` creado, `400` petición inválida, `401` API key inválida, `404` no encontrado, `409` conflicto (duplicado / stock insuficiente / ya completado), `503` API desactivada.

---

## Endpoints

### Estado general

| Método | Ruta | Descripción |
|--------|------|-------------|
| GET | `/api/v1/status` | Resumen: nº platos/ingredientes, déficits de stock, listas abiertas |

### Ingredientes

| Método | Ruta | Descripción |
|--------|------|-------------|
| GET | `/api/v1/ingredients?with_stock=1` | Lista ingredientes (opcionalmente con stock) |
| GET | `/api/v1/ingredients/<id>` | Detalle de un ingrediente con stock |
| POST | `/api/v1/ingredients` | Crear ingrediente |

**Crear ingrediente** — `POST /api/v1/ingredients`

```json
{
  "name": "Arroz",
  "unit": "g",
  "stock": 1000
}
```

`stock` es opcional (cantidad inicial, se suma al almacén).

### Platos

| Método | Ruta | Descripción |
|--------|------|-------------|
| GET | `/api/v1/dishes` | Lista platos con sus ingredientes |
| GET | `/api/v1/dishes/<id>` | Detalle de un plato |
| POST | `/api/v1/dishes` | Crear plato |
| POST | `/api/v1/dishes/<dish_id>/ingredients` | Añadir o actualizar un ingrediente del plato (upsert) |
| PUT | `/api/v1/dishes/<dish_id>/ingredients/<ingredient_id>` | Cambiar la cantidad de un ingrediente del plato (también PATCH) |
| DELETE | `/api/v1/dishes/<dish_id>/ingredients/<ingredient_id>` | Quitar un ingrediente del plato |

**Crear plato** — `POST /api/v1/dishes`

```json
{
  "name": "Tortilla de patatas",
  "description": "Receta de la abuela",
  "ingredients": [
    {"ingredient_id": 1, "quantity": 600},
    {"ingredient_id": 2, "quantity": 4}
  ]
}
```

**Añadir/actualizar ingrediente de un plato (upsert)** — `POST /api/v1/dishes/<dish_id>/ingredients`

Si el ingrediente ya está en el plato, se actualiza su cantidad; si no, se añade.
Devuelve el plato completo (con 201 si se añadió, 200 si se actualizó).

```json
{
  "ingredient_id": 10,
  "quantity": 5
}
```

- Se puede usar `ingredient_name` en lugar de `ingredient_id` (p.ej. `"Ajos"`).
- `dish_id` en el body es opcional; si se incluye debe coincidir con la URL.
- `quantity` debe ser > 0 (es la cantidad para 1 porción del plato).

**Cambiar cantidad** — `PUT /api/v1/dishes/<dish_id>/ingredients/<ingredient_id>`

```json
{"quantity": 5}
```

**Quitar ingrediente del plato** — `DELETE /api/v1/dishes/<dish_id>/ingredients/<ingredient_id>`

### Almacén (stock)

| Método | Ruta | Descripción |
|--------|------|-------------|
| GET | `/api/v1/pantry` | Stock completo (`?deficit=1` solo déficits) |
| POST | `/api/v1/pantry` | Actualizar stock (registrar compra, consumir, etc.) |

**Actualizar stock** — `POST /api/v1/pantry`

```json
{
  "ingredient_id": 1,
  "quantity": 500,
  "operation": "add"
}
```

- `operation`: `add` (sumar, default — ideal para registrar una compra), `set` (fijar valor exacto), `subtract` (restar).
- Se puede usar `ingredient_name` en lugar de `ingredient_id`.
- Actualiza `stock_actual` y `stock_planificado` a la vez (misma lógica que la UI).
- **Atajo para fijar el valor exacto**: `{"ingredient_id": 1, "stock_actual": 0}` equivale a `{"quantity": 0, "operation": "set"}`. Útil cuando el usuario dice "ahora me quedan X de ...".
- `add` sin `quantity` (o con `quantity` ausente) devuelve error 400 en lugar de no hacer nada.

### Calendario / planificación

| Método | Ruta | Descripción |
|--------|------|-------------|
| GET | `/api/v1/calendar?start=YYYY-MM-DD&days=7` | Ver planificación (default: hoy, 7 días) |
| GET | `/api/v1/calendar?start=YYYY-MM-DD&days=1&meal=lunch` | Ver solo un tipo de comida (`meal` acepta `breakfast`/`lunch`/`dinner` o `desayuno`/`almuerzo`/`cena`) |
| POST | `/api/v1/calendar/assign` | Asignar plato a una comida |
| POST | `/api/v1/calendar/special` | Marcar "pedir comida" o "comer fuera" |
| DELETE | `/api/v1/calendar/meal` | Eliminar una comida (devuelve stock planificado) |
| POST | `/api/v1/calendar/confirm` | Confirmar comida ejecutada (descuenta stock actual) |

**Asignar plato(s)** — `POST /api/v1/calendar/assign`

Formato simple (un plato):

```json
{
  "date": "2026-12-25",
  "meal_type": "lunch",
  "dish_id": 3,
  "portions": 2
}
```

Formato múltiple (varios platos en la misma comida):

```json
{
  "date": "2026-12-25",
  "meal_type": "lunch",
  "dishes": [
    {"dish_id": 17},
    {"dish_id": 4, "portions": 2},
    {"dish_name": "Ensalada de Lechuga"}
  ]
}
```

- `meal_type`: `breakfast` | `lunch` | `dinner` (también se aceptan los alias `meal`,
  `desayuno`, `almuerzo`/`comida`, `cena`)
- Se puede usar `dish_name` en lugar de `dish_id`
- `portions` default: 1
- Descuenta los ingredientes del stock planificado (puede quedar negativo = hay que comprar)
- Si algún plato no existe, devuelve 404 y **no se asigna ninguno** (operación atómica)

**Comida especial** — `POST /api/v1/calendar/special`

```json
{
  "date": "2026-12-25",
  "meal_type": "dinner",
  "special_type": "order"
}
```

- `special_type`: `order` (pedir comida) | `eat_out` (comer fuera)

### Lista de compra

| Método | Ruta | Descripción |
|--------|------|-------------|
| GET | `/api/v1/shopping?open=1` | Listar listas de compra |
| GET | `/api/v1/shopping/<id>` | Detalle con items |
| POST | `/api/v1/shopping/generate` | Generar lista desde déficits de stock |
| POST | `/api/v1/shopping/<id>/complete` | Completar lista y añadir al stock |
| DELETE | `/api/v1/shopping/<id>` | Eliminar lista |

**Generar lista** — `POST /api/v1/shopping/generate`

```json
{"name": "Compra semanal"}
```

Crea items para cada ingrediente con `stock_planificado` negativo. Devuelve `409` si no hay nada que comprar.

**Registrar compra realizada** — `POST /api/v1/shopping/<id>/complete`

```json
{
  "items": [
    {"item_id": 1, "quantity": 650},
    {"item_id": 2, "quantity": 12}
  ]
}
```

- `items` es opcional: permite ajustar las cantidades realmente compradas antes de completar.
- Al completar, cada item se suma al stock (`stock_actual` y `stock_planificado`) y la lista se marca como `completed`.

---

## Flujo típico para una IA

1. **Consultar estado**: `GET /api/v1/status` y `GET /api/v1/pantry?deficit=1`
2. **Planificar**: `POST /api/v1/calendar/assign` para cada comida de la semana
3. **Generar lista de compra**: `POST /api/v1/shopping/generate`
4. **Tras la compra**: `POST /api/v1/shopping/<id>/complete` (añade todo al stock)
5. **Tras cocinar**: `POST /api/v1/calendar/confirm` (descuenta del stock actual)

## Notas de seguridad

- Usa siempre HTTPS en producción (ver `DEPLOY_UBUNTU.md`).
- No compartas la API key en repositorios; mantenla solo en `.env` (que está en `.gitignore`).
- Si se expone públicamente, considera añadir rate-limiting (p. ej. `flask-limiter`).
