"""Venezuelan demo name pools and helpers to guarantee unique (first_name, last_name) per user."""

FIRST_NAMES = [
    'Alejandro', 'Beatriz', 'Camilo', 'Daniela', 'Ernesto', 'Fabiola', 'Gabriel', 'Helena',
    'Ignacio', 'Jesús', 'Karla', 'Leonardo', 'Mariana', 'Néstor', 'Oriana', 'Pablo',
    'Raquel', 'Samuel', 'Andrea', 'Bruno', 'Carolina', 'Diego', 'Elena', 'Francisco',
    'Gloria', 'Héctor', 'Isabel', 'Javier', 'Lorena', 'Manuel', 'Natalia', 'Óscar',
    'Patricia', 'Ricardo', 'Sofía', 'Tomás', 'Valentina', 'Wilmer', 'Yolanda', 'Zulay',
    'Adriana', 'Rafael', 'Mónica', 'Luis', 'Verónica', 'Gustavo', 'Paola', 'Eduardo',
]

LAST_NAMES = [
    'Acosta', 'Briceño', 'Castillo', 'Delgado', 'Escalona', 'Fuenmayor', 'González', 'Herrera',
    'Ibarra', 'Jiménez', 'Linares', 'Mendoza', 'Navarro', 'Ochoa', 'Paredes', 'Quintero',
    'Rojas', 'Salazar', 'Torres', 'Urdaneta', 'Vargas', 'Zambrano', 'Álvarez', 'Bermúdez',
    'Colmenares', 'Durán', 'Echeverría', 'Figueroa', 'Guevara', 'Hernández', 'Istúriz', 'Leal',
    'Márquez', 'Núñez', 'Ortega', 'Pérez', 'Ramírez', 'Suárez', 'Tovar', 'Villarroel',
    'Aponte', 'Blanco', 'Chacón', 'Díaz', 'Medina', 'Peña', 'Rivas', 'Sánchez',
]


def _key(first, last):
    return (first or '').strip().lower(), (last or '').strip().lower()


def taken_name_keys(user_model, exclude_pk=None):
    qs = user_model.objects.exclude(first_name='', last_name='')
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return {_key(f, l) for f, l in qs.values_list('first_name', 'last_name')}


def next_unique_full_name(taken: set, seed: int = 0):
    """
    Return a (first_name, last_name) pair not present in `taken` (lowercased keys), deterministically
    walking the FIRST_NAMES x LAST_NAMES grid from `seed`. Registers the pair into `taken`.
    """
    nf, nl = len(FIRST_NAMES), len(LAST_NAMES)
    total = nf * nl
    for step in range(total):
        i = (seed + step * 7) % total  # 7 is coprime with total -> visits every combination
        first, last = FIRST_NAMES[i % nf], LAST_NAMES[(i // nf + i) % nl]
        if _key(first, last) not in taken:
            taken.add(_key(first, last))
            return first, last
    # Grid exhausted: append a second surname to stay unique
    n = 2
    while True:
        first, last = FIRST_NAMES[seed % nf], f"{LAST_NAMES[seed % nl]} {LAST_NAMES[(seed + n) % nl]}"
        if _key(first, last) not in taken:
            taken.add(_key(first, last))
            return first, last
        n += 1
