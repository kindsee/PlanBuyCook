# Base de Conocimiento para Agente IA — PlanBuyCook

> **Propósito**: Este documento es la fuente de conocimiento para un agente IA que gestiona
> la aplicación PlanBuyCook a través de su API REST (`/api/v1`). Describe el dominio,
> las reglas de negocio, los datos y los flujos de trabajo correctos.
>
> Documentación complementaria: [`API_IA.md`](API_IA.md) (referencia de endpoints),
> [`FILOSOFIA_SIMPLIFICADA.md`](FILOSOFIA_SIMPLIFICADA.md) (filosofía del sistema).

---

## 1. ¿Qué es PlanBuyCook?

Aplicación web (Flask + MariaDB) para gestionar el ciclo completo de la comida doméstica:

1. **Planificar** comidas en un calendario (desayuno, almuerzo, cena por día)
2. **Descontar** automáticamente los ingredientes de cada plato planificado
3. **Generar** la lista de la compra con lo que falta
4. **Registrar** la compra realizada (añade al stock)
5. **Confirmar** las comidas ejecutadas (descuenta del stock real)

## 2. Conceptos de dominio (CRÍTICOS)

### 2.1 Doble contador de stock

Cada ingrediente tiene DOS contadores. El agente NUNCA debe confundirlos:

| Campo | Significado | ¿Puede ser negativo? |
|---|---|---|
| `stock_actual` | Lo que hay FÍSICAMENTE en casa | No (en la práctica) |
| `stock_planificado` | `stock_actual` − lo ya planificado | **Sí** (negativo = hay que comprar) |

**Regla de oro**: `stock_planificado < 0` significa "si planificas más, tendrás que comprar".

### 2.2 Momentos en que se mueve el stock

| Evento | stock_actual | stock_planificado |
|---|---|---|
| Planificar plato (`calendar/assign`) | — | −cantidad × porciones |
| Eliminar comida planificada (`DELETE calendar/meal`) | — | +cantidad devuelta |
| Comida especial (order/eat_out) | — | no consume |
| Confirmar comida ejecutada (`calendar/confirm`) | −cantidad | — |
| Registrar compra (`pantry` con `add`) | +cantidad | +cantidad |
| Completar lista de compra (`shopping/<id>/complete`) | +cantidad | +cantidad |

### 2.3 Comidas (Meal)

- Tipos (`meal_type`): `breakfast`, `lunch`, `dinner` — una de cada por día.
- Una comida puede contener **varios platos** (cada uno con sus `portions`).
- **Comidas especiales** (`special_type`): `order` (pedir comida) y `eat_out` (comer fuera).
  No consumen ingredientes. Asignar una especial **elimina** los platos previos de esa comida
  (devolviendo su stock planificado).
- `confirmed`: indica que la comida se ejecutó realmente (botón ✓ en la UI).

### 2.4 Platos (Dish)

- Un plato tiene ingredientes con **cantidades fijas para 1 porción** (en la unidad del ingrediente).
- Ejemplo: "Tortilla" = 600 g patatas + 4 unidades huevos + 50 ml aceite.
- Planificar "Tortilla x3" descuenta 1800 g patatas, 12 huevos, 150 ml aceite.

### 2.5 Unidades de medida

Unidades habituales: `g`, `kg`, `ml`, `l`, `unidades`. **No hay conversión automática entre
unidades**: si un plato pide "600 g de patatas" y el stock está en "kg", son magnitudes
independientes. El agente debe usar siempre la unidad del ingrediente tal como está definida.

## 3. Autenticación

- Todos los endpoints requieren header `X-API-Key: <clave>` (configurada en `.env` como `API_KEY`).
- `401` = clave ausente/incorrecta. `503` = API desactivada (no hay `API_KEY` en el servidor).

## 4. Formato de respuestas

```json
{"ok": true,  "data": { ... }}
{"ok": false, "error": "mensaje descriptivo"}
```

| Código | Significado |
|---|---|
| 200 | OK |
| 201 | Recurso creado |
| 400 | Petición inválida (falta campo, formato incorrecto) |
| 401 | API key inválida |
| 404 | Recurso no encontrado |
| 409 | Conflicto (duplicado, stock insuficiente, lista ya completada, nada que comprar) |
| 500 | Error interno |
| 503 | API desactivada |

## 5. Referencia rápida de endpoints

Base: `http://<host>:5001/api/v1`

### Consultas (GET)

| Endpoint | Uso |
|---|---|
| `/status` | Resumen: nº platos/ingredientes, déficits de stock, listas abiertas. **Empezar siempre aquí.** |
| `/ingredients?with_stock=1` | Ingredientes con su stock |
| `/ingredients/<id>` | Detalle de ingrediente |
| `/dishes` | Platos con sus ingredientes y cantidades |
| `/dishes/<id>` | Detalle de plato |
| `/pantry` | Stock completo (`?deficit=1` solo lo que falta comprar) |
| `/calendar?start=YYYY-MM-DD&days=7` | Planificación de un período (default: hoy, 7 días) |
| `/calendar?start=YYYY-MM-DD&days=1&meal=lunch` | Solo un tipo de comida (`meal` acepta `breakfast`/`lunch`/`dinner` o `desayuno`/`almuerzo`/`cena`) |
| `/shopping?open=1` | Listas de compra (`?open=1` solo abiertas) |
| `/shopping/<id>` | Detalle de lista con items |

### Acciones (POST / DELETE)

| Endpoint | Uso |
|---|---|
| `POST /ingredients` | Crear ingrediente `{name, unit, stock?}` |
| `POST /dishes` | Crear plato `{name, description?, ingredients: [{ingredient_id, quantity}]}` |
| `POST /dishes/<dish_id>/ingredients` | Añadir o actualizar (upsert) un ingrediente de un plato `{ingredient_id|ingredient_name, quantity}` |
| `PUT /dishes/<dish_id>/ingredients/<ingredient_id>` | Cambiar cantidad de un ingrediente en un plato `{quantity}` (también acepta PATCH) |
| `DELETE /dishes/<dish_id>/ingredients/<ingredient_id>` | Quitar un ingrediente de un plato |
| `POST /pantry` | Mover stock `{ingredient_id|ingredient_name, quantity, operation: add|set|subtract}`. Atajo para fijar valor exacto: `{ingredient_id, stock_actual: X}` (= set). Nunca llamar sin `quantity`/`stock_actual` |
| `POST /calendar/assign` | Planificar plato(s): `{date, meal_type, dish_id|dish_name, portions}` o varios con `"dishes": [{dish_id, portions?}, ...]`. `meal_type` acepta alias: `meal`, `desayuno`, `almuerzo`, `cena` |
| `POST /calendar/special` | Marcar order/eat_out `{date, meal_type, special_type}` |
| `DELETE /calendar/meal` | Eliminar comida `{date, meal_type}` (devuelve stock planificado) |
| `POST /calendar/confirm` | Confirmar comida ejecutada `{date, meal_type}` |
| `POST /shopping/generate` | Generar lista desde déficits `{name?}` |
| `POST /shopping/<id>/complete` | Registrar compra y añadir al stock `{items?: [{item_id, quantity}]}` |
| `DELETE /shopping/<id>` | Eliminar lista de compra |

## 6. Flujos de trabajo correctos

### 6.1 Planificar la semana (flujo principal)

```
1. GET  /status                          → visión general
2. GET  /dishes                          → catálogo disponible
3. GET  /pantry?deficit=1                → qué falta ya
4. POST /calendar/assign                 → para cada comida de cada día
5. GET  /calendar?start=...&days=7       → verificar la planificación
6. POST /shopping/generate               → lista de compra con los déficits
7. GET  /shopping/<id>                   → mostrar la lista al usuario
```

### 6.2 Registrar una compra realizada

```
1. GET  /shopping?open=1                 → encontrar la lista abierta
2. GET  /shopping/<id>                   → ver items
3. POST /shopping/<id>/complete          → con cantidades reales si difieren:
   {"items": [{"item_id": 1, "quantity": 650}]}
   (si se omite "items", se compran las cantidades exactas de la lista)
```

Alternativa sin lista: `POST /pantry` con `operation: "add"` por cada producto comprado.

### 6.3 Registrar lo que se cocinó

```
1. GET  /calendar?start=hoy&days=1       → ver comidas del día
2. POST /calendar/confirm                → {date, meal_type} por cada comida ejecutada
```

### 6.4 Cambios de planes

- Cambiar porciones: eliminar la comida (`DELETE /calendar/meal`) y reasignar con las porciones nuevas.
- Un día no se cocina: `POST /calendar/special` con `order` o `eat_out`.
- Eliminar una comida **devuelve** los ingredientes al stock planificado (no hay que compensar a mano).

## 7. Reglas y restricciones para el agente

1. **Nunca inventar IDs**: consultar primero `/dishes` e `/ingredients` para obtener los IDs reales.
2. **No modificar `stock_actual` directamente** salvo para registrar compras o correcciones
   explícitas del usuario. La planificación mueve solo `stock_planificado`.
3. **No planificar en el pasado** sin indicación explícita del usuario.
4. **Portions ≥ 1** (entero). No existen medias porciones.
5. **Un plato puede repetirse** en varias comidas/días; no hay restricción de unicidad.
6. **Nombres de ingredientes son únicos**: si `POST /ingredients` devuelve 409, buscar el
   existente con `GET /ingredients?with_stock=1` y reutilizarlo.
7. **409 en `/shopping/generate`** = no hay nada que comprar (todos los déficits cubiertos).
   No es un error, informar al usuario.
8. **409 en `/pantry` con `subtract`** = no hay stock físico suficiente. Ofrecer alternativas.
9. **Confirmar una comida ya confirmada** devuelve 409. Usar la UI para desconfirmar.
10. **Fechas siempre en formato `YYYY-MM-DD`** (ISO 8601).
11. Las comidas especiales (`order`, `eat_out`) **no generan déficit de stock**.
12. Al completar una lista de compra, los items **no comprados** también se añaden al stock
    (con su `quantity_to_buy`). Si el usuario no compró algo, ajustar con `items` antes de completar.

## 8. Modelo de datos (resumen)

```
Ingredient (id, name*, unit)                    * nombre único
PantryStock (ingredient_id*, stock_actual, stock_planificado)
Dish (id, name, description)
DishIngredient (dish_id, ingredient_id, quantity>0)     -- cantidad para 1 porción
Day (id, date*)                                          -- un registro por fecha
Meal (day_id, meal_type*, special_type?, confirmed)      -- breakfast|lunch|dinner
MealDish (meal_id, dish_id, portions, batch_id?, percentage?)
ShoppingList (id, name, start_date, end_date, completed)
ShoppingItem (shopping_list_id, ingredient_id, quantity_needed, quantity_available, quantity_to_buy, purchased)
DishBatch (dish_id, preparation_date, percentage_remaining)  -- lotes preparados (uso avanzado, gestionado desde la UI)
```

## 9. Ejemplos de conversación → API

| El usuario dice... | El agente debe... |
|---|---|
| "¿Qué hay en casa?" | `GET /pantry` |
| "¿Qué me falta para esta semana?" | `GET /pantry?deficit=1` |
| "Planifica tortilla el martes para 4" | `GET /dishes` → localizar ID → `POST /calendar/assign {date: próximo martes, meal_type: según contexto, portions: 4}` |
| "El jueves ceno fuera" | `POST /calendar/special {date: jueves, meal_type: dinner, special_type: eat_out}` |
| "Hazme la lista de la compra" | `POST /shopping/generate` → `GET /shopping/<id>` → presentar items |
| "Ya he comprado todo" | `POST /shopping/<id>/complete` (lista abierta más reciente) |
| "Compré 650 g de arroz" | `POST /pantry {ingredient_name: "Arroz", quantity: 650, operation: "add"}` |
| "Anoche hicimos la paella" | `POST /calendar/confirm {date: ayer, meal_type: ...}` |
| "Crea un plato con X e Y" | Verificar/crear ingredientes → `POST /dishes` |
| "Cambia la receta de Migas a 5 ajos" | `GET /dishes` → localizar IDs → `POST /dishes/<dish_id>/ingredients {ingredient_id, quantity: 5}` (upsert) o `PUT /dishes/<dish_id>/ingredients/<ingredient_id> {quantity: 5}` |
| "¿Qué hay planificado?" | `GET /calendar` |
| "¿Qué hay hoy para comer?" | `GET /calendar?days=1&meal=lunch` (o `almuerzo`) → responder con los platos de ese día |
| "¿Qué ceno mañana?" | `GET /calendar?start=<fecha de mañana en ISO>&days=1&meal=dinner` |

## 10. Errores comunes y cómo reaccionar

| Error | Causa | Reacción del agente |
|---|---|---|
| 401 | API key incorrecta | Avisar de problema de configuración, no reintentar |
| 404 dish/ingredient | ID o nombre inexistente | Reconsultar catálogo y proponer alternativas |
| 409 ingrediente duplicado | Nombre ya existe | Reutilizar el existente |
| 409 stock insuficiente | `subtract` sin stock físico | Informar cantidad disponible, sugerir compra |
| 409 lista completada | Ya se registró la compra | Verificar con `GET /shopping/<id>` |
| 409 comida ya confirmada | Doble confirmación | Informar que ya estaba registrada |
| 400 fecha inválida | Formato no ISO | Corregir a `YYYY-MM-DD` |

## 11. Buenas prácticas

- **Consultar antes de escribir**: siempre `GET` antes de un `POST` destructivo o de asignación.
- **Verificar después de escribir**: tras planificar, `GET /calendar` para confirmar.
- **Agrupar operaciones**: planificar la semana completa y luego generar UNA lista de compra.
- **Presentar unidades siempre**: "1,5 kg de arroz", nunca "1,5 de arroz".
- **Ser transparente con los déficits**: si al planificar algo queda negativo, avisar de que
  habrá que comprar ese ingrediente.
