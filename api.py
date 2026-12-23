"""
API REST para acceso por IA / integraciones externas - PlanBuyCook

Blueprint independiente con autenticación por API Key (header X-API-Key).

Diseñado para que una IA pueda:
- Consultar platos, ingredientes y stock
- Crear ingredientes y platos
- Planificar comidas en el calendario
- Generar listas de compra
- Registrar compras realizadas (añadir al stock)

Todos los endpoints devuelven JSON con el formato:
    {"ok": true, "data": ...}   o   {"ok": false, "error": "mensaje"}

Montado bajo /api/v1
"""
from datetime import datetime, date, timedelta
from functools import wraps

from flask import Blueprint, request, jsonify, current_app

from config import Config
from models import (
    db, Day, Meal, MealDish, Dish, DishIngredient, Ingredient,
    PantryStock, ShoppingList, ShoppingItem, DishBatch
)
from services import (
    PantryService, MealService, ShoppingListService,
    CalendarService, StockError
)


api_bp = Blueprint('api', __name__, url_prefix='/api/v1')

MEAL_TYPES = ['breakfast', 'lunch', 'dinner']
SPECIAL_TYPES = ['order', 'eat_out']


# ==================== AUTENTICACIÓN ====================

def require_api_key(f):
    """Decorador que exige la API Key en el header X-API-Key"""
    @wraps(f)
    def decorated(*args, **kwargs):
        expected_key = Config.API_KEY
        # Sin clave configurada: la API queda desactivada por seguridad
        if not expected_key:
            return jsonify({'ok': False, 'error': 'API no configurada. Define API_KEY en .env'}), 503
        provided = request.headers.get('X-API-Key', '')
        if provided != expected_key:
            return jsonify({'ok': False, 'error': 'API Key inválida o ausente (header X-API-Key)'}), 401
        return f(*args, **kwargs)
    return decorated


# ==================== HELPERS ====================

def get_json_body():
    """Obtiene el cuerpo JSON de la petición (dict) o None"""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def parse_date(value, default=None):
    """Parsea una fecha ISO (YYYY-MM-DD). Lanza ValueError si es inválida."""
    if not value:
        if default is not None:
            return default
        raise ValueError("Fecha requerida en formato YYYY-MM-DD")
    return datetime.strptime(str(value), '%Y-%m-%d').date()


def serialize_ingredient(ing, include_stock=False):
    """Serializa un ingrediente"""
    result = {
        'id': ing.id,
        'name': ing.name,
        'unit': ing.unit,
    }
    if include_stock:
        stock = PantryStock.query.filter_by(ingredient_id=ing.id).first()
        result['stock'] = {
            'actual': stock.stock_actual if stock else 0.0,
            'planificado': stock.stock_planificado if stock else 0.0,
        }
    return result


def serialize_dish(dish, include_ingredients=True):
    """Serializa un plato"""
    result = {
        'id': dish.id,
        'name': dish.name,
        'description': dish.description,
    }
    if include_ingredients:
        result['ingredients'] = [
            {
                'ingredient_id': di.ingredient_id,
                'name': di.ingredient.name,
                'quantity': di.quantity,
                'unit': di.ingredient.unit,
            }
            for di in dish.ingredients
        ]
    return result


def serialize_meal(meal):
    """Serializa una comida (Meal)"""
    return {
        'id': meal.id,
        'meal_type': meal.meal_type,
        'special_type': meal.special_type,
        'confirmed': meal.confirmed,
        'dishes': [
            {
                'meal_dish_id': md.id,
                'dish_id': md.dish_id,
                'name': md.dish.name,
                'portions': md.portions,
                'batch_id': md.batch_id,
                'percentage': md.percentage,
            }
            for md in meal.meal_dishes
        ],
    }


def serialize_day(day, meal_filter=None):
    """Serializa un día del calendario con sus comidas.

    meal_filter: si se indica ('breakfast'|'lunch'|'dinner'), solo se
    incluye ese tipo de comida en la respuesta.
    """
    meals = {m.meal_type: m for m in day.meals}
    included = [meal_filter] if meal_filter else MEAL_TYPES
    return {
        'date': day.date.isoformat(),
        'meals': {
            mt: (serialize_meal(meals[mt]) if mt in meals else None)
            for mt in included
        },
    }


def serialize_shopping_list(sl, include_items=True):
    """Serializa una lista de compra"""
    result = {
        'id': sl.id,
        'name': sl.name,
        'start_date': sl.start_date.isoformat(),
        'end_date': sl.end_date.isoformat(),
        'completed': sl.completed,
        'total_items': len(sl.items),
    }
    if include_items:
        result['items'] = [
            {
                'id': item.id,
                'ingredient_id': item.ingredient_id,
                'name': item.ingredient.name,
                'unit': item.ingredient.unit,
                'quantity_needed': item.quantity_needed,
                'quantity_available': item.quantity_available,
                'quantity_to_buy': item.quantity_to_buy,
                'purchased': item.purchased,
            }
            for item in sl.items
        ]
    return result


def api_error(message, status=400):
    """Respuesta de error estándar"""
    return jsonify({'ok': False, 'error': str(message)}), status


# Alias tolerantes para meal_type (útil para agentes IA)
MEAL_TYPE_ALIASES = {
    'breakfast': 'breakfast', 'desayuno': 'breakfast',
    'lunch': 'lunch', 'almuerzo': 'lunch', 'comida': 'lunch',
    'dinner': 'dinner', 'cena': 'dinner',
}


def normalize_meal_type(data, allow_query=False):
    """
    Extrae y normaliza meal_type del body (o query string).
    Acepta 'meal_type' o 'meal', en inglés o español.
    Retorna (valor_normalizado, None) o (None, mensaje_error).
    """
    raw = data.get('meal_type') or data.get('meal')
    if not raw and allow_query:
        raw = request.args.get('meal_type') or request.args.get('meal')
    if not raw:
        return None, "Falta 'meal_type' (breakfast | lunch | dinner)"
    normalized = MEAL_TYPE_ALIASES.get(str(raw).strip().lower())
    if not normalized:
        return None, (f"'meal_type' inválido: '{raw}'. Valores aceptados: "
                      "breakfast, lunch, dinner (o desayuno, almuerzo, cena)")
    return normalized, None


# ==================== ESTADO GENERAL ====================

@api_bp.route('/status', methods=['GET'])
@require_api_key
def status():
    """Resumen general: nº de platos, ingredientes, déficits de stock, listas abiertas"""
    deficits = PantryStock.query.filter(PantryStock.stock_planificado < 0).all()
    open_lists = ShoppingList.query.filter_by(completed=False).all()
    return jsonify({
        'ok': True,
        'data': {
            'dishes_count': Dish.query.count(),
            'ingredients_count': Ingredient.query.count(),
            'stock_deficits': [
                {
                    'ingredient_id': s.ingredient_id,
                    'name': s.ingredient.name,
                    'unit': s.ingredient.unit,
                    'to_buy': abs(s.stock_planificado),
                }
                for s in deficits
            ],
            'open_shopping_lists': [sl.id for sl in open_lists],
        }
    })


# ==================== INGREDIENTES ====================

@api_bp.route('/ingredients', methods=['GET'])
@require_api_key
def list_ingredients():
    """Lista todos los ingredientes (con stock opcional: ?with_stock=1)"""
    with_stock = request.args.get('with_stock', '0') in ('1', 'true', 'yes')
    ingredients = Ingredient.query.order_by(Ingredient.name).all()
    return jsonify({
        'ok': True,
        'data': [serialize_ingredient(i, include_stock=with_stock) for i in ingredients]
    })


@api_bp.route('/ingredients', methods=['POST'])
@require_api_key
def create_ingredient():
    """Crea un ingrediente. Body: {"name": "...", "unit": "g|kg|ml|l|unidades", "stock": 0}"""
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")
    name = (data.get('name') or '').strip()
    unit = (data.get('unit') or '').strip()
    if not name or not unit:
        return api_error("Campos requeridos: name, unit")
    if Ingredient.query.filter_by(name=name).first():
        return api_error(f"Ya existe un ingrediente llamado '{name}'", 409)
    ing = Ingredient(name=name, unit=unit)
    db.session.add(ing)
    db.session.flush()
    # Stock inicial opcional
    initial = data.get('stock', 0)
    try:
        initial = float(initial)
    except (TypeError, ValueError):
        initial = 0.0
    if initial != 0:
        PantryService.update_stock_actual(ing.id, initial, operation='add', auto_commit=False)
    db.session.commit()
    return jsonify({'ok': True, 'data': serialize_ingredient(ing, include_stock=True)}), 201


@api_bp.route('/ingredients/<int:ingredient_id>', methods=['GET'])
@require_api_key
def get_ingredient(ingredient_id):
    """Detalle de un ingrediente con stock"""
    ing = Ingredient.query.get(ingredient_id)
    if not ing:
        return api_error("Ingrediente no encontrado", 404)
    return jsonify({'ok': True, 'data': serialize_ingredient(ing, include_stock=True)})


# ==================== PLATOS ====================

@api_bp.route('/dishes', methods=['GET'])
@require_api_key
def list_dishes():
    """Lista todos los platos con sus ingredientes"""
    dishes = Dish.query.order_by(Dish.name).all()
    return jsonify({'ok': True, 'data': [serialize_dish(d) for d in dishes]})


@api_bp.route('/dishes/<int:dish_id>', methods=['GET'])
@require_api_key
def get_dish(dish_id):
    """Detalle de un plato"""
    dish = Dish.query.get(dish_id)
    if not dish:
        return api_error("Plato no encontrado", 404)
    return jsonify({'ok': True, 'data': serialize_dish(dish)})


@api_bp.route('/dishes', methods=['POST'])
@require_api_key
def create_dish():
    """
    Crea un plato. Body:
    {
        "name": "Tortilla de patatas",
        "description": "opcional",
        "ingredients": [{"ingredient_id": 1, "quantity": 200}, ...]
    }
    """
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")
    name = (data.get('name') or '').strip()
    if not name:
        return api_error("Campo requerido: name")
    ingredients_data = data.get('ingredients') or []
    if not isinstance(ingredients_data, list) or not ingredients_data:
        return api_error("Se requiere una lista 'ingredients' con al menos un ingrediente")

    # Validar ingredientes antes de crear nada
    dish_ingredients = []
    for item in ingredients_data:
        try:
            ing_id = int(item.get('ingredient_id'))
            quantity = float(item.get('quantity'))
        except (TypeError, ValueError):
            return api_error("Cada ingrediente requiere 'ingredient_id' (int) y 'quantity' (número > 0)")
        if quantity <= 0:
            return api_error("La cantidad debe ser mayor que 0")
        ing = Ingredient.query.get(ing_id)
        if not ing:
            return api_error(f"Ingrediente {ing_id} no encontrado", 404)
        dish_ingredients.append((ing, quantity))

    dish = Dish(name=name, description=data.get('description'))
    db.session.add(dish)
    db.session.flush()
    for ing, quantity in dish_ingredients:
        db.session.add(DishIngredient(dish_id=dish.id, ingredient_id=ing.id, quantity=quantity))
    db.session.commit()
    return jsonify({'ok': True, 'data': serialize_dish(dish)}), 201


# ==================== INGREDIENTES DE UN PLATO ====================

def _get_dish_or_error(dish_id):
    """Devuelve (dish, None) o (None, respuesta_de_error)"""
    dish = Dish.query.get(dish_id)
    if not dish:
        return None, api_error(f"Plato {dish_id} no encontrado", 404)
    return dish, None


def _resolve_ingredient_from_body(data):
    """Devuelve (ingredient, None) o (None, respuesta_de_error).
    Acepta 'ingredient_id' (int) o 'ingredient_name' (str)."""
    ing = None
    if data.get('ingredient_id'):
        try:
            ing = Ingredient.query.get(int(data['ingredient_id']))
        except (TypeError, ValueError):
            return None, api_error(f"'ingredient_id' inválido: {data['ingredient_id']}", 400)
    elif data.get('ingredient_name'):
        ing = Ingredient.query.filter_by(name=str(data['ingredient_name']).strip()).first()
    if not ing:
        return None, api_error(
            "Ingrediente no encontrado (usa ingredient_id o ingredient_name)", 404)
    return ing, None


def _parse_quantity(data):
    """Devuelve (quantity, None) o (None, respuesta_de_error)"""
    try:
        quantity = float(data.get('quantity'))
    except (TypeError, ValueError):
        return None, api_error("Se requiere 'quantity' (número > 0)")
    if quantity <= 0:
        return None, api_error("La cantidad debe ser mayor que 0")
    return quantity, None


@api_bp.route('/dishes/<int:dish_id>/ingredients', methods=['POST'])
@require_api_key
def add_dish_ingredient(dish_id):
    """
    Añade un ingrediente a un plato, o actualiza su cantidad si ya existe (upsert).

    Body: {"ingredient_id": 10, "quantity": 5}
          (o {"ingredient_name": "Ajos", "quantity": 5})
    """
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")

    dish, err = _get_dish_or_error(dish_id)
    if err:
        return err

    # Coherencia opcional: si el body incluye dish_id, debe coincidir con la URL
    if data.get('dish_id') is not None:
        try:
            body_dish_id = int(data['dish_id'])
        except (TypeError, ValueError):
            return api_error(f"'dish_id' inválido: {data['dish_id']}")
        if body_dish_id != dish_id:
            return api_error(
                f"'dish_id' del body ({body_dish_id}) no coincide con la URL ({dish_id})")

    ing, err = _resolve_ingredient_from_body(data)
    if err:
        return err
    quantity, err = _parse_quantity(data)
    if err:
        return err

    existing = DishIngredient.query.filter_by(
        dish_id=dish.id, ingredient_id=ing.id).first()
    created = False
    if existing:
        existing.quantity = quantity
    else:
        db.session.add(DishIngredient(dish_id=dish.id, ingredient_id=ing.id, quantity=quantity))
        created = True
    db.session.commit()
    return jsonify({'ok': True, 'data': serialize_dish(dish)}), (201 if created else 200)


@api_bp.route('/dishes/<int:dish_id>/ingredients/<int:ingredient_id>', methods=['PUT', 'PATCH'])
@require_api_key
def update_dish_ingredient(dish_id, ingredient_id):
    """
    Actualiza la cantidad de un ingrediente en un plato.
    Body: {"quantity": 5}
    """
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")

    dish, err = _get_dish_or_error(dish_id)
    if err:
        return err
    di = DishIngredient.query.filter_by(
        dish_id=dish_id, ingredient_id=ingredient_id).first()
    if not di:
        return api_error(
            f"El ingrediente {ingredient_id} no pertenece al plato {dish_id}", 404)
    quantity, err = _parse_quantity(data)
    if err:
        return err

    di.quantity = quantity
    db.session.commit()
    return jsonify({'ok': True, 'data': serialize_dish(dish)})


@api_bp.route('/dishes/<int:dish_id>/ingredients/<int:ingredient_id>', methods=['DELETE'])
@require_api_key
def remove_dish_ingredient(dish_id, ingredient_id):
    """Elimina un ingrediente de un plato."""
    dish, err = _get_dish_or_error(dish_id)
    if err:
        return err
    di = DishIngredient.query.filter_by(
        dish_id=dish_id, ingredient_id=ingredient_id).first()
    if not di:
        return api_error(
            f"El ingrediente {ingredient_id} no pertenece al plato {dish_id}", 404)
    db.session.delete(di)
    db.session.commit()
    return jsonify({'ok': True, 'data': serialize_dish(dish)})


# ==================== ALMACÉN (STOCK) ====================

@api_bp.route('/pantry', methods=['GET'])
@require_api_key
def get_pantry():
    """Stock completo del almacén. Filtro opcional: ?deficit=1 (solo negativos)"""
    only_deficit = request.args.get('deficit', '0') in ('1', 'true', 'yes')
    query = PantryStock.query.join(Ingredient)
    if only_deficit:
        query = query.filter(PantryStock.stock_planificado < 0)
    stocks = query.order_by(Ingredient.name).all()
    return jsonify({
        'ok': True,
        'data': [
            {
                'ingredient_id': s.ingredient_id,
                'name': s.ingredient.name,
                'unit': s.ingredient.unit,
                'stock_actual': s.stock_actual,
                'stock_planificado': s.stock_planificado,
                'last_updated': s.last_updated.isoformat() if s.last_updated else None,
            }
            for s in stocks
        ]
    })


@api_bp.route('/pantry', methods=['POST'])
@require_api_key
def update_pantry_stock():
    """
    Actualiza el stock de un ingrediente (p.ej. registrar una compra).

    Body:
    {
        "ingredient_id": 1,          # o "ingredient_name": "Arroz"
        "quantity": 500,
        "operation": "add"           # add | set | subtract  (default: add)
    }

    Atajo compatible: {"ingredient_id": 1, "stock_actual": 0}
    equivale a {"quantity": 0, "operation": "set"} (fija el valor exacto).
    """
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")

    ing = None
    if data.get('ingredient_id'):
        ing = Ingredient.query.get(int(data['ingredient_id']))
    elif data.get('ingredient_name'):
        ing = Ingredient.query.filter_by(name=data['ingredient_name'].strip()).first()
    if not ing:
        return api_error("Ingrediente no encontrado (usa ingredient_id o ingredient_name)", 404)

    has_quantity = 'quantity' in data
    has_stock_actual = 'stock_actual' in data

    # Compatibilidad: {"stock_actual": X} equivale a {"quantity": X, "operation": "set"}
    if has_stock_actual and not has_quantity:
        has_quantity = True
        data = dict(data, quantity=data['stock_actual'])
        if 'operation' not in data:
            data['operation'] = 'set'

    try:
        quantity = float(data.get('quantity', 0))
    except (TypeError, ValueError):
        return api_error("'quantity' debe ser un número")
    if quantity < 0:
        return api_error("'quantity' no puede ser negativa")

    operation = data.get('operation', 'add')
    if operation not in ('add', 'set', 'subtract'):
        return api_error("'operation' debe ser 'add', 'set' o 'subtract'")

    # Evitar no-ops silenciosos: falta el campo de cantidad
    if not has_quantity:
        return api_error(
            "Falta 'quantity' (o 'stock_actual' para fijar el valor exacto). "
            "Ejemplo: {\"ingredient_id\": 1, \"quantity\": 500, \"operation\": \"add\"} "
            "o {\"ingredient_id\": 1, \"stock_actual\": 0}"
        )

    try:
        stock = PantryService.update_stock_actual(ing.id, quantity, operation=operation)
    except StockError as e:
        return api_error(e, 409)

    return jsonify({
        'ok': True,
        'data': {
            'ingredient_id': ing.id,
            'name': ing.name,
            'unit': ing.unit,
            'stock_actual': stock.stock_actual,
            'stock_planificado': stock.stock_planificado,
        }
    })


# ==================== CALENDARIO / PLANIFICACIÓN ====================

@api_bp.route('/calendar', methods=['GET'])
@require_api_key
def get_calendar():
    """
    Devuelve los días planificados.
    Parámetros:
      - start=YYYY-MM-DD (default: hoy)
      - days=N (1..31, default: 7)
      - meal=breakfast|lunch|dinner (o desayuno, almuerzo, comida, cena)
        → devuelve solo ese tipo de comida en cada día
    """
    try:
        start = parse_date(request.args.get('start'), default=datetime.now().date())
    except ValueError as e:
        return api_error(e)
    try:
        num_days = int(request.args.get('days', 7))
    except ValueError:
        num_days = 7
    num_days = max(1, min(num_days, 31))

    meal_filter = None
    raw_meal = request.args.get('meal_type') or request.args.get('meal')
    if raw_meal:
        meal_filter = MEAL_TYPE_ALIASES.get(str(raw_meal).strip().lower())
        if not meal_filter:
            return api_error(
                f"'meal' inválido: '{raw_meal}'. Valores aceptados: "
                "breakfast, lunch, dinner (o desayuno, almuerzo, cena)"
            )

    days = []
    for i in range(num_days):
        current = start + timedelta(days=i)
        day = Day.query.filter_by(date=current).first()
        if day:
            days.append(serialize_day(day, meal_filter=meal_filter))
        else:
            included = [meal_filter] if meal_filter else MEAL_TYPES
            days.append({'date': current.isoformat(),
                         'meals': {mt: None for mt in included}})
    return jsonify({'ok': True, 'data': days})


@api_bp.route('/calendar/assign', methods=['POST'])
@require_api_key
def assign_dish_to_meal():
    """
    Asigna uno o varios platos a una comida (planifica).
    Descuenta del stock planificado.

    Body (formato simple, un plato):
    {
        "date": "2026-12-25",
        "meal_type": "lunch",        # breakfast | lunch | dinner
        "dish_id": 3,                # o "dish_name": "Tortilla"
        "portions": 2                # default 1
    }

    Body (formato múltiple, varios platos en la misma comida):
    {
        "date": "2026-12-25",
        "meal_type": "lunch",
        "dishes": [{"dish_id": 17}, {"dish_id": 4, "portions": 2}]
    }
    """
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")

    try:
        day_date = parse_date(data.get('date'))
    except ValueError as e:
        return api_error(e)

    meal_type, err = normalize_meal_type(data)
    if err:
        return api_error(err)

    # Normalizar a lista de platos: acepta "dishes": [...] o dish_id/dish_name simple
    dishes_data = data.get('dishes')
    if isinstance(dishes_data, list) and dishes_data:
        entries = dishes_data
    elif data.get('dish_id') or data.get('dish_name'):
        entries = [{'dish_id': data.get('dish_id'),
                    'dish_name': data.get('dish_name'),
                    'portions': data.get('portions', 1)}]
    else:
        return api_error("Se requiere 'dish_id'/'dish_name' o una lista 'dishes'")

    # Resolver y validar todos los platos ANTES de asignar ninguno
    resolved = []
    for entry in entries:
        if not isinstance(entry, dict):
            return api_error("Cada elemento de 'dishes' debe ser un objeto")
        dish = None
        if entry.get('dish_id'):
            try:
                dish = Dish.query.get(int(entry['dish_id']))
            except (TypeError, ValueError):
                return api_error(f"'dish_id' inválido: {entry['dish_id']}")
        elif entry.get('dish_name'):
            dish = Dish.query.filter_by(name=str(entry['dish_name']).strip()).first()
        if not dish:
            return api_error(
                f"Plato no encontrado: {entry.get('dish_id') or entry.get('dish_name')} "
                "(usa dish_id o dish_name)", 404)
        try:
            portions = int(entry.get('portions', 1))
        except (TypeError, ValueError):
            return api_error("'portions' debe ser un entero >= 1")
        if portions < 1:
            return api_error("'portions' debe ser al menos 1")
        resolved.append((dish, portions))

    day = CalendarService.get_or_create_day(day_date)
    try:
        for dish, portions in resolved:
            MealService.add_dish_to_meal(day.id, meal_type, dish.id, portions=portions)
    except ValueError as e:
        return api_error(e)
    except Exception as e:
        return api_error(e, 500)

    meal = Meal.query.filter_by(day_id=day.id, meal_type=meal_type).first()
    return jsonify({'ok': True, 'data': serialize_meal(meal)}), 201


@api_bp.route('/calendar/special', methods=['POST'])
@require_api_key
def assign_special():
    """
    Marca una comida como especial: "order" (pedir comida) o "eat_out" (comer fuera).

    Body: {"date": "2026-12-25", "meal_type": "dinner", "special_type": "order"}
    """
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")

    try:
        day_date = parse_date(data.get('date'))
    except ValueError as e:
        return api_error(e)

    meal_type, err = normalize_meal_type(data)
    if err:
        return api_error(err)
    special_type = data.get('special_type')
    if special_type not in SPECIAL_TYPES:
        return api_error(f"'special_type' debe ser uno de: {', '.join(SPECIAL_TYPES)}")

    day = CalendarService.get_or_create_day(day_date)
    try:
        meal = MealService.assign_special_to_meal(day.id, meal_type, special_type)
    except Exception as e:
        return api_error(e, 500)
    return jsonify({'ok': True, 'data': serialize_meal(meal)}), 201


@api_bp.route('/calendar/meal', methods=['DELETE'])
@require_api_key
def remove_meal():
    """
    Elimina una comida completa (devuelve stock planificado).
    Body o query: {"date": "2026-12-25", "meal_type": "lunch"}
    """
    data = get_json_body() or {}
    date_str = data.get('date') or request.args.get('date')
    try:
        day_date = parse_date(date_str)
    except ValueError as e:
        return api_error(e)
    meal_type, err = normalize_meal_type(data, allow_query=True)
    if err:
        return api_error(err)

    day = Day.query.filter_by(date=day_date).first()
    if not day:
        return api_error("Ese día no tiene planificación", 404)
    try:
        MealService.remove_meal(day.id, meal_type)
    except Exception as e:
        return api_error(e, 500)
    return jsonify({'ok': True, 'data': {'removed': True, 'date': day_date.isoformat(), 'meal_type': meal_type}})


@api_bp.route('/calendar/confirm', methods=['POST'])
@require_api_key
def confirm_meal():
    """
    Confirma que una comida se ejecutó (descuenta del stock actual).
    Body: {"date": "2026-12-25", "meal_type": "lunch"}
    """
    data = get_json_body()
    if not data:
        return api_error("Cuerpo JSON requerido")
    try:
        day_date = parse_date(data.get('date'))
    except ValueError as e:
        return api_error(e)
    meal_type, err = normalize_meal_type(data)
    if err:
        return api_error(err)

    day = Day.query.filter_by(date=day_date).first()
    if not day:
        return api_error("Ese día no tiene planificación", 404)
    meal = day.get_meal(meal_type)
    if not meal:
        return api_error("Esa comida no está asignada", 404)
    try:
        MealService.confirm_meal(meal.id)
    except ValueError as e:
        return api_error(e, 409)
    except Exception as e:
        return api_error(e, 500)
    return jsonify({'ok': True, 'data': serialize_meal(meal)})


# ==================== LISTA DE COMPRA ====================

@api_bp.route('/shopping', methods=['GET'])
@require_api_key
def list_shopping():
    """Lista todas las listas de compra (sin items). Filtro: ?open=1"""
    only_open = request.args.get('open', '0') in ('1', 'true', 'yes')
    query = ShoppingList.query.order_by(ShoppingList.created_at.desc())
    if only_open:
        query = query.filter_by(completed=False)
    return jsonify({'ok': True, 'data': [serialize_shopping_list(sl, include_items=False) for sl in query.all()]})


@api_bp.route('/shopping/<int:list_id>', methods=['GET'])
@require_api_key
def get_shopping(list_id):
    """Detalle de una lista de compra con sus items"""
    sl = ShoppingList.query.get(list_id)
    if not sl:
        return api_error("Lista de compra no encontrada", 404)
    return jsonify({'ok': True, 'data': serialize_shopping_list(sl)})


@api_bp.route('/shopping/generate', methods=['POST'])
@require_api_key
def generate_shopping():
    """
    Genera una lista de compra a partir del stock planificado negativo.
    Body opcional: {"name": "Compra semanal"}
    """
    data = get_json_body() or {}
    try:
        sl = ShoppingListService.generate_shopping_list_from_stock(name=data.get('name'))
    except ValueError as e:
        return api_error(e, 409)
    except Exception as e:
        return api_error(e, 500)
    return jsonify({'ok': True, 'data': serialize_shopping_list(sl)}), 201


@api_bp.route('/shopping/<int:list_id>/complete', methods=['POST'])
@require_api_key
def complete_shopping(list_id):
    """
    Marca la lista como completada y añade los items al stock (compra realizada).
    Body opcional: {"items": [{"item_id": 1, "quantity": 600}, ...]} para ajustar
    cantidades reales compradas antes de completar.
    """
    sl = ShoppingList.query.get(list_id)
    if not sl:
        return api_error("Lista de compra no encontrada", 404)
    if sl.completed:
        return api_error("Esta lista ya está completada", 409)

    data = get_json_body() or {}
    items_data = data.get('items') or []
    if items_data:
        items_by_id = {item.id: item for item in sl.items}
        for entry in items_data:
            try:
                item = items_by_id[int(entry.get('item_id'))]
                quantity = float(entry.get('quantity'))
            except (TypeError, ValueError, KeyError):
                return api_error("Cada item requiere 'item_id' (int) y 'quantity' (número >= 0)")
            if quantity < 0:
                return api_error("'quantity' no puede ser negativa")
            item.quantity_to_buy = quantity

    try:
        ShoppingListService.complete_shopping_list(list_id)
    except Exception as e:
        return api_error(e, 500)

    db.session.refresh(sl)
    return jsonify({'ok': True, 'data': serialize_shopping_list(sl)})


@api_bp.route('/shopping/<int:list_id>', methods=['DELETE'])
@require_api_key
def delete_shopping(list_id):
    """Elimina una lista de compra"""
    sl = ShoppingList.query.get(list_id)
    if not sl:
        return api_error("Lista de compra no encontrada", 404)
    db.session.delete(sl)
    db.session.commit()
    return jsonify({'ok': True, 'data': {'deleted': list_id}})


# ==================== MANEJO DE ERRORES ====================

@api_bp.errorhandler(404)
def not_found(e):
    return jsonify({'ok': False, 'error': 'Endpoint no encontrado'}), 404


@api_bp.errorhandler(500)
def internal_error(e):
    db.session.rollback()
    return jsonify({'ok': False, 'error': 'Error interno del servidor'}), 500
