"""The little film of a conversion (drawn with QPainter, no picture files): one cast of coloured data tiles travels from
the disc to the PSP. Every converter step maps to a scene; while a long step runs, scenes that explain how the port
works take turns with it.

    film = Film(lang); view = ConvertStory(film)
    film.start(); film.set_step("compile"); film.set_progress("compile", done / total); film.finish(); film.fail()

Every scene is played to its end: when the converter is faster than the film, its steps wait in a queue and the film
follows. Only an error is shown at once. The Film outlives the widget (the window builds its pages anew)."""
import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QImage, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

W, H = 720.0, 312.0                         # the drawing's own units; scaled to the widget
N = 60                                      # data tiles
BLEND = 1.15                                # seconds from scene to scene

BG0, BG1, GRID = QColor(13, 17, 28), QColor(19, 25, 40), QColor(255, 255, 255, 9)
BLUE, ORANGE, GREEN = QColor(70, 120, 220), QColor(240, 150, 50), QColor(90, 210, 140)
CYAN, YELLOW, WHITE = QColor(70, 205, 220), QColor(245, 200, 75), QColor(214, 222, 240)
DIM, BODY, RED = QColor(58, 68, 98), QColor(28, 36, 57), QColor(230, 90, 85)
CAST = (BLUE, ORANGE, GREEN, CYAN, BLUE, YELLOW)

SCENE_OF = {"identify": "disc", "extract": "read", "analysis": "scan", "translate": "translate", "extras": "modules",
            "modules": "modules", "prepare": "modules", "compile": "compile", "link": "pack", "prx": "pack",
            "eboot": "pack", "stage": "copy", "movies": "movies", "verify": "verify"}

# While a long step runs, the film tells how the port works: the step's own scene and these take turns.
# Numbers in them were measured on a real PSP: github.com/SandstoneDev/PSPBench and .../PS2RCBench.
EXPLAIN = ("chips", "recomp", "ark", "stream", "hle", "sound", "arkmem", "ge", "frame", "faster", "minus", "detour", "trade", "memory", "texture", "buffers",
           "me", "far", "controls", "reader", "yours", "eboot")
OWN = {"translate": ("translate", "width"), "compile": ("compile", "cores")}      # a long step's own scenes, in turn
EXTRA = {n for own in OWN.values() for n in own[1:]}
LONG = {"scan", "translate", "modules", "compile", "copy", "movies"}
# seconds of one whole pass of a scene, blend included: no scene is left before that
DUR = dict(disc=5.4, read=6.2, scan=9.4, translate=7.4, modules=6.2, compile=7.4, pack=6.2, copy=6.2, movies=7.0, verify=6.4,
           chips=13.8, recomp=10.2, hle=9.5, me=11.0, ge=9.5, memory=9.5, eboot=10.5,
           width=10.4, cores=9.5, stream=11.0, sound=9.5, frame=10.0, texture=9.6, far=10.0, controls=12.0, yours=9.5,
           ark=11.0, arkmem=9.5, faster=11.5, minus=10.5, detour=10.5, trade=11.5, buffers=11.0, reader=10.0)
COUNTED = {"compile", "copy", "verify"}     # scenes that show the step's progress

# title, line under it; per language ("en" when a language is missing)
TEXT = {
    "en": {
        "idle": ("Ready to convert", "Press the button above: the film shows what the converter is doing"),
        "disc": ("The PS2 disc", "Checking that this is the right game and version"),
        "read": ("PS2 disc -> PC", "Reading the game's program and the disc map"),
        "scan": ("Taking the program apart", "Finding every function of the game and who calls whom"),
        "translate": ("Static recompilation", "Code for the PS2 processor (MIPS R5900) becomes C, once, on this PC"),
        "modules": ("Game modules", "Sound, settings and 3D parts are generated from your disc"),
        "compile": ("psp-gcc", "The compiler turns C into code for the PSP's Allegrex processor"),
        "pack": ("EBOOT.PBP", "The parts are linked into one PSP program"),
        "copy": ("Memory Stick", "The game's files move into the PSP folder"),
        "movies": ("Movies", "PS2 video is converted for the PSP"),
        "verify": ("Final check", "Every file is compared once more"),
        "done": ("Ready", "The game starts from the PSP menu"),
        "error": ("Stopped", "Finished steps are kept: the next run goes on from here"),
        "chips": ("Who does whose work", ""),
        "recomp": ("One instruction at a time", "No emulator inside: the PSP runs code translated in advance"),
        "hle": ("HLE: the PSP answers instead of the PS2", "Calls to the PS2 system are caught and done by PSP functions"),
        "me": ("Three chips work at the same time", "While Allegrex runs the game, ME mixes sound and prepares geometry"),
        "ge": ("GE: the PSP's graphics chip", "3D models become a list of commands, and GE draws 480 x 272 from it"),
        "memory": ("The PS2's memory inside the PSP", "That is why a PSP with 64 MB is needed"),
        "eboot": ("What is inside EBOOT.PBP", "One file holds the program and everything the PSP menu shows"),
        "width": ("Only the bits that are needed", "PS2 numbers are up to 128 bits wide: where 32 are enough, the code gets shorter and faster"),
        "cores": ("Why this takes a few minutes", "The game has about 12,000 functions; the compiler works on several files at once"),
        "stream": ("The city comes in pieces", "Only the surroundings are in memory, the rest is read from the Memory Stick on the way"),
        "sound": ("48 voices at once", "The PS2 had a sound chip for that; here ME mixes all voices in software"),
        "frame": ("One frame of the game", "This round is run up to 30 times a second"),
        "texture": ("Textures", "Their pixels lie in the PS2's order; in the PSP's own order GE draws them 1.8 times faster"),
        "far": ("Far away costs less", "Distant models are simpler, distant people think every second frame"),
        "controls": ("Fewer buttons, same controls", "What the PSP does not have is on SELECT combinations; you can change them"),
        "ark": ("ARK speeds up the whole PSP", 'Its "443" profile gave 454 MHz on a PSP-3008. It is optional: every console has its own limit'),
        "arkmem": ("ARK opens more memory", 'With "Use Extra Memory" a game gets 51 MB instead of 24: PS2RC needs it'),
        "faster": ("The card is faster than the disc", "A PS2 disc gives up to 5.3 MB a second, the PSP's memory card gave 17 in our test"),
        "minus": ("The main drawback: speed", "A busy city with 25 % of the people and cars: about 21 frames on an overclocked PSP, 15 without it"),
        "detour": ("Why a translation is slower", "It repeats every step of the PS2. A native port is written for the PSP and goes straight"),
        "trade": ("Each way has its price", "A native port wins in speed, a translation keeps the program of the PS2"),
        "buffers": ("Three pictures take turns", "In the PS2RCBench test that gave 26 frames a second, two pictures gave 20"),
        "reader": ("Reading does not stop the game", "A separate thread reads the files: the longest frame of the test fell from 51 to 30 ms"),
        "yours": ("The game comes from your disc", "PS2RC itself holds no game files: everything is made on this PC"),
        "routes": ("EE -> Allegrex: the game's code, translated in advance", "VU0 -> Allegrex: its small programs become normal code",
                   "VU1 -> ME: geometry is prepared by the second processor", "SPU2 -> ME: all sound voices are mixed in software",
                   "GS -> GE: the picture is drawn by the PSP's graphics chip", "IOP -> HLE: disc, pad and saves go through PSP functions"),
        "w": dict(game="Game", ps2call="asks the PS2", psp="PSP answers", disc="disc", pad="buttons", frame="frame", card="saves",
                  logic="logic", anim="animation", cmds="scene", sound="sound", geo="geometry", draw="drawing", now="now",
                  model="3D model", list="commands", screen="screen", mb="MB", ram="PS2 memory", code="game code", buf="textures, sound, system", title="title", icon="icon", back="background", music="menu music", prog="Allegrex program", data="game data", conf="settings",
                  bit="bit", core="processor cores", voices="48 voices", stereo="stereo", scene="3D scene", pic="picture", each="every frame",
                  second="every 2nd frame", fog="fog", stick="Right stick", dpad="D-pad", rules="translation rules", own="own PSP code", yourdisc="your disc", files="C files", ready="ready",
                  mhz="MHz", ps2disc="PS2 disc", mstick="PSP memory card", times="3.2 times faster", native="native port", limit="the limit of the game itself", oced="PS2RC on an overclocked PSP", persec="frames in one second", about="about %d",
                  trade="speed; easier to make faster; the same program as on the PS2; less code written by hand", bdraw="being drawn",
                  bready="ready", bshow="on the screen", inside="read by the game itself", apart="separate thread", ms="ms", asked="ARK setting"),
    },
    "ru": {
        "idle": ("Всё готово", "Нажмите кнопку конвертации: ролик покажет, что происходит"),
        "disc": ("Диск PS2", "Проверяем, что это нужная игра и версия"),
        "read": ("Диск PS2 \u2192 компьютер", "Читаем программу игры и карту диска"),
        "scan": ("Разбираем программу", "Ищем все функции игры и кто кого вызывает"),
        "translate": ("Статическая рекомпиляция", "Код для процессора PS2 (MIPS R5900) один раз переводится в C на этом компьютере"),
        "modules": ("Модули игры", "Звук, настройки и 3D создаются из вашего диска"),
        "compile": ("psp-gcc", "Компилятор превращает C в код для процессора PSP, Allegrex"),
        "pack": ("EBOOT.PBP", "Части собираются в одну программу для PSP"),
        "copy": ("Memory Stick", "Файлы игры переезжают в папку PSP"),
        "movies": ("Ролики", "Видео PS2 переделывается для PSP"),
        "verify": ("Последняя проверка", "Каждый файл сверяется ещё раз"),
        "done": ("Готово", "Игра запускается из меню PSP"),
        "error": ("Остановлено", "Готовые этапы сохранены: в следующий раз продолжим отсюда"),
        "chips": ("Кто за кого работает", ""),
        "recomp": ("Команда за командой", "Внутри нет эмулятора: PSP выполняет заранее переведённый код"),
        "hle": ("HLE: вместо PS2 отвечает PSP", "Обращения игры к системе PS2 перехватываются и выполняются функциями PSP"),
        "me": ("Три чипа работают одновременно", "Пока Allegrex ведёт игру, ME сводит звук и готовит геометрию"),
        "ge": ("GE: графический чип PSP", "3D-модели превращаются в список команд, и GE рисует по нему кадр 480 \u00d7 272"),
        "memory": ("Память PS2 внутри PSP", "Поэтому нужна PSP с 64 МБ памяти"),
        "eboot": ("Что внутри EBOOT.PBP", "В одном файле лежит программа и всё, что показывает меню PSP"),
        "width": ("Только нужные биты", "Числа PS2 бывают до 128 бит: где хватает 32, код становится короче и быстрее"),
        "cores": ("Почему это занимает несколько минут", "В игре около 12 000 функций, компилятор обрабатывает сразу несколько файлов"),
        "stream": ("Город приходит по частям", "В памяти только то, что рядом, остальное читается с Memory Stick по дороге"),
        "sound": ("48 голосов сразу", "У PS2 для этого был звуковой чип, здесь все голоса программно сводит ME"),
        "frame": ("Один кадр игры", "Этот круг повторяется до 30 раз в секунду"),
        "texture": ("Текстуры", "Их точки лежат в порядке PS2. Если разложить их как удобно PSP, GE рисует в 1,8 раза быстрее"),
        "far": ("Дальнее стоит дешевле", "Далёкие модели проще, а далёкие люди думают через кадр"),
        "controls": ("Кнопок меньше, управление то же", "Чего нет на PSP, вынесено на сочетания с SELECT, их можно поменять"),
        "ark": ("ARK ускоряет всю PSP", 'Профиль "443" дал на PSP-3008 454 МГц. Это по желанию: у каждой консоли свой предел'),
        "arkmem": ("ARK открывает больше памяти", 'С настройкой "Use Extra Memory" игра получает 51 МБ вместо 24: без этого PS2RC не работает'),
        "faster": ("Карта памяти быстрее диска", "Диск PS2 отдаёт до 5,3 МБ в секунду, карта памяти PSP в нашем тесте отдала 17"),
        "minus": ("Главный минус: скорость", "Центр города, 25 % людей и машин: с разгоном PSP около 21 кадра, без разгона около 15"),
        "detour": ("Почему перевод медленнее", "Он повторяет каждый шаг PS2. Нативный порт написан сразу для PSP и идёт напрямую"),
        "trade": ("У каждого способа своя цена", "Нативный порт выигрывает в скорости, перевод сохраняет программу с PS2"),
        "buffers": ("Три картинки по очереди", "В тесте PS2RCBench так вышло 26 кадров в секунду, а с двумя картинками 20"),
        "reader": ("Чтение не тормозит игру", "Файлы читает отдельный поток: самый долгий кадр в тесте сократился с 51 до 30 мс"),
        "yours": ("Игра берётся с вашего диска", "В самом PS2RC файлов игры нет: всё создаётся на этом компьютере"),
        "routes": ("EE \u2192 Allegrex: код игры, переведённый заранее", "VU0 \u2192 Allegrex: его маленькие программы стали обычным кодом",
                   "VU1 \u2192 ME: геометрию готовит второй процессор", "SPU2 \u2192 ME: все голоса звука сводятся программно",
                   "GS \u2192 GE: картинку рисует графический чип PSP", "IOP \u2192 HLE: диск, кнопки и сохранения идут через функции PSP"),
        "w": dict(game="Игра", ps2call="просит у PS2", psp="отвечает PSP", disc="диск", pad="кнопки", frame="кадр", card="сохранения",
                  logic="логика", anim="анимация", cmds="сцена", sound="звук", geo="геометрия", draw="рисование", now="сейчас",
                  model="3D-модель", list="команды", screen="экран", mb="МБ", ram="память PS2", code="код игры", buf="текстуры, звук, система", title="название", icon="иконка", back="фон", music="музыка меню", prog="программа Allegrex", data="данные игры", conf="настройки",
                  bit="бит", core="ядра процессора", voices="48 голосов", stereo="стерео", scene="3D-сцена", pic="картинка", each="каждый кадр",
                  second="через кадр", fog="туман", stick="Правый стик", dpad="крестовина", rules="правила перевода", own="свой код для PSP", yourdisc="ваш диск", files="файлы C", ready="готово",
                  mhz="МГц", ps2disc="диск PS2", mstick="карта памяти PSP", times="в 3,2 раза быстрее", native="нативный порт", limit="предел самой игры", oced="PS2RC на PSP с разгоном", persec="кадров за одну секунду", about="около %d",
                  trade="скорость; легче ускорять дальше; та же программа, что на PS2; меньше кода вручную", bdraw="рисуется",
                  bready="готова", bshow="на экране", inside="читает сама игра", apart="отдельный поток", ms="мс", asked="настройка ARK"),
    },
}

_r = random.Random(7)
RND = [(_r.random(), _r.random(), _r.random()) for _ in range(N)]


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def smooth(x):
    x = clamp(x)
    return x * x * x * (x * (6 * x - 15) + 10)


def span(t, a, b):
    return smooth((t - a) / (b - a))


def back(x):                                # a soft overshoot
    x = clamp(x) - 1
    return 1 + 2.2 * x * x * x + 1.2 * x * x


def mix(a, b, k):
    return a + (b - a) * k


def mixc(a, b, k):
    k = clamp(k)
    return QColor(int(mix(a.red(), b.red(), k)), int(mix(a.green(), b.green(), k)), int(mix(a.blue(), b.blue(), k)))


def fade(u, a=0.12, b=0.88):                # 0 at both ends of a flow, 1 in the middle
    return smooth(u / a) * smooth((1 - u) / (1 - b))


# ------------------------------------------------------------------------------------- where the tiles are, per scene
# f(i, t, lt, pct) -> x, y, size, colour, alpha, rotation; t: the film's clock, lt: seconds in this scene, pct or None

def disc_pose(lt):
    up, go = span(lt, 0.75, 1.5), span(lt, 1.35, 2.5)
    return (mix(mix(206, 206, up), 452, go), mix(mix(152, 92, up), 132, go) - 26 * math.sin(math.pi * go), mix(34, 84, go),
            mix(0.22, 1.0, span(lt, 0.9, 1.9)))                             # x, y, radius, how flat it is seen


def t_disc(i, t, lt, pct):
    x, y, r, flat = disc_pose(lt)
    ring = i % 3
    a = 2 * math.pi * (i // 3) / (N // 3) + t * 1.5 + ring * 0.16
    q = r * (0.45 + 0.2 * ring)
    beam = math.cos(a - 1.0) > 0.86
    return (x + q * math.cos(a), y + q * math.sin(a) * flat, r * 0.115, mixc(CAST[i % 6], WHITE, 0.65 if beam else 0),
            span(lt, 0.8, 1.5), math.degrees(a))


def t_read(i, t, lt, pct):
    u = (t * 0.27 + i / N * 1.0 + RND[i][0] * 0.05) % 1.0
    lane = (i % 5) - 2
    x = mix(176, 540, u)
    y = 134 + lane * mix(9, 15, u) - math.sin(math.pi * u) * (44 + lane * 7) + 3 * math.sin(t * 3 + i)
    return x, y, mix(8, 13, math.sin(math.pi * u)), CAST[i % 6], fade(u), 200 * u


def grid(i, cols, x, y, dx, dy):
    return x + (i % cols) * dx, y + (i // cols) * dy


def lens(t):
    return 360 + 150 * math.sin(t * 0.72), 126 + 46 * math.sin(t * 1.44 + 0.6)


def t_scan(i, t, lt, pct):
    x, y = grid(i, 12, 173, 62, 34, 32)
    lx, ly = lens(t)
    near = smooth(1 - (math.hypot(x - lx, y - ly) - 14) / 58)
    wide = 1 + 0.5 * (RND[i][1] > 0.6)
    return x, y, (11 + 6 * near) * wide ** 0.5, mixc(mixc(CAST[i % 6], DIM, 0.62), CAST[i % 6], near), 1, 0


def t_translate(i, t, lt, pct):
    u = (t * 0.17 + i / N) % 1.0
    if u < 0.5:                                                             # PS2 code: mixed sizes, loose
        k = u / 0.5
        lane = (RND[i][0] - 0.5) * 96
        return (mix(76, 360, k), 132 + lane * (1 - smooth(k) * 0.9) + 5 * math.sin(t * 2 + i), 9 + 6 * RND[i][1],
                ORANGE if i % 3 else YELLOW, smooth(k / 0.14) * smooth((1 - k) / 0.2), 90 * RND[i][2] + 60 * k)
    k = (u - 0.5) / 0.5                                                     # C: even, in rows
    lane = (i % 4 - 1.5) * 25
    return (mix(360, 644, k), 132 + lane * smooth(k / 0.35), 12, GREEN if i % 3 else CYAN,
            smooth(k / 0.2) * smooth((1 - k) / 0.14), 0)


def t_modules(i, t, lt, pct):
    card, k = i % 3, i // 3
    f = (lt - 0.5 - card * 0.5 - k * 0.13) / 0.8                            # each falls once and stays: the cards fill up
    sx, sy = 160 + card * 160 + (k % 5) * 20, 196 - (k // 5) * 20
    return sx, mix(28, sy, back(clamp(f))), 14, (BLUE, ORANGE, GREEN)[card], smooth(f / 0.3), 0


def t_compile(i, t, lt, pct):
    x, y = grid(i, 10, 288, 82, 16, 20)
    p = pct if pct is not None else (t * 0.16) % 1.25
    d = p * N - i
    pulse = 0.5 + 0.5 * math.sin(t * 6 - i * 0.6)
    if d >= 1:
        return x, y, 12, GREEN, 1, 0
    if d > -5:                                                              # the units being built right now
        return x, y, 11 + 2.5 * pulse, mixc(ORANGE, YELLOW, pulse), 1, 0
    return x, y, 9, DIM, 0.9, 0


def t_pack(i, t, lt, pct):
    u = (t * 0.22 + i / N) % 1.0
    a = 2 * math.pi * (i % 5) / 5 + u * 4.4
    q = 186 * (1 - smooth(u)) ** 0.9
    return (360 + q * 1.35 * math.cos(a), 134 + q * 0.56 * math.sin(a), mix(13, 7, u), mixc(CAST[i % 6], GREEN, u),
            fade(u, 0.12, 0.86), math.degrees(a))


def t_copy(i, t, lt, pct):
    u = (t * 0.3 + i / N) % 1.0
    lane = i % 3 - 1
    return (mix(196, 528, smooth(u) * 0.35 + u * 0.65), 136 + lane * 17 * (1 - u * 0.4) - 40 * math.sin(math.pi * u), 11,
            CAST[i % 6], fade(u), 0)


def t_movies(i, t, lt, pct):
    f, k = divmod(i, 12)
    pitch, run = 112.0, 5 * 112.0
    x0 = (f * pitch + t * 62) % run - 60                                    # the frame's left edge; runs into the stick
    n = int((f * pitch + t * 62) // run)
    c, r = k % 4, k // 4
    ball = abs((f + n * 5) % 6 - 3) * 1.0                                   # a tiny picture that moves from frame to frame
    lit = (c == int(ball) and r == 1) or r == 2 and c == (f + n) % 4
    return (x0 + 21 + c * 20, 112 + r * 20, 16, YELLOW if lit and r == 1 else GREEN if r == 2 else BLUE,
            smooth((x0 + 40) / 60) * smooth((548 - (x0 + 21 + c * 20)) / 34) * (1 if lit or r != 1 else 0.7), 0)


def scan_y(t):
    return 132 + 62 * math.sin(t * 1.5)


def t_verify(i, t, lt, pct):
    x, y = grid(i, 10, 311.5, 100, 10.8, 14)
    done = pct is not None and i < pct * N
    near = smooth(1 - abs(y - scan_y(t)) / 24)
    c = GREEN if done else mixc(BLUE, GREEN, 0.25 + 0.75 * (0.5 + 0.5 * math.sin(t * 1.5 - 1.4 - (y - 132) / 62)))
    return x, y, 8 + 2.5 * near, mixc(c, WHITE, 0.6 * near), 1, 0


def t_done(i, t, lt, pct):
    a = 2 * math.pi * i / N
    k = span(lt, 1.35 + RND[i][0] * 0.4, 2.1 + RND[i][0] * 0.4)             # into the screen ...
    q = 1.0 + 0.05 * math.sin(t * 2 + i)
    x, y = 360 + 250 * q * math.cos(a + lt * 0.35), 130 + 104 * q * math.sin(a + lt * 0.35)
    if k < 1:
        return mix(x, 360, k), mix(y, 128, k), mix(11, 4, k), CAST[i % 6], 1 - 0.9 * k * k, 160 * k
    u = (t * 0.24 + RND[i][1]) % 1.0                                        # ... and out again as a few sparks
    q = 1 + 0.42 * smooth(u)
    return (360 + 176 * q * math.cos(a), 130 + 74 * q * math.sin(a), 7 * (1 - u) + 2, CAST[i % 6],
            (0.9 if i % 3 == 0 else 0) * math.sin(math.pi * u), 180 * u)


def t_error(i, t, lt, pct):
    row = 0 if i < 26 else 1 if i < 46 else 2
    k = i - (0, 26, 46)[row]
    n = (26, 20, 14)[row]
    return (360 + (k - (n - 1) / 2) * 17 + 4 * (RND[i][0] - 0.5), 228 - row * 14, 13, mixc(DIM, CAST[i % 6], 0.18), 1,
            30 * (RND[i][2] - 0.5))


# ---- how the port works
PS2_CHIPS = {n: (48, 44 + 29.5 * k, 190, 25) for k, n in enumerate(("EE", "VU0", "VU1", "SPU2", "GS", "IOP"))}
PSP_CHIPS = {"Allegrex": (482, 44, 190, 54.5), "ME": (482, 103, 190, 54.5), "GE": (482, 162, 190, 25), "HLE": (482, 191.5, 190, 25)}
ROUTES = (("EE", "Allegrex", BLUE), ("VU0", "Allegrex", CYAN), ("VU1", "ME", ORANGE), ("SPU2", "ME", YELLOW),
          ("GS", "GE", GREEN), ("IOP", "HLE", RED))
ROUTE_T = 2.0


def one_by_one(lt, each, n):
    """which of n steps is shown now and for how long already; the last one stays: a scene that begins again at its
    first step while it fades out looks broken"""
    lt = max(0.0, lt - 1.2)
    k = min(n - 1, int(lt / each))
    return k, lt - k * each


def route_now(lt):
    return one_by_one(lt, ROUTE_T, 6)[0]


def route(n, u):
    a, b, _c = ROUTES[n]
    ax, ay, aw, ah = PS2_CHIPS[a]
    bx, by, bw, bh = PSP_CHIPS[b]
    x0, y0, x1 = ax + aw, ay + ah / 2, bx
    y1 = by + bh * {0: 0.3, 1: 0.7, 2: 0.3, 3: 0.7}.get(n, 0.5)
    k = smooth(u)
    return mix(x0, x1, u), mix(y0, y1, k)


def t_chips(i, t, lt, pct):
    n, k = i % 6, i // 6
    u = (t * 0.32 + k / 10) % 1.0
    x, y = route(n, u)
    on = n == route_now(lt)
    return x, y, 11 if on else 6, ROUTES[n][2] if on else mixc(DIM, ROUTES[n][2], 0.35), fade(u, 0.08, 0.92) * (1 if on else 0.5), 0


ASM = (("lw     v0, 16(a0)", "r2 = LW(r4 + 16);", "lw     v0, 16(t0)"),
       ("daddu  v1, v0, a1", "r3 = r2 + r5;", "addu   v1, v0, a1"),
       ("mul.s  f3, f1, f2", "f3 = f1 * f2;", "mul.s  f3, f1, f2"),
       ("paddw  a2, a2, a3", "for 4 words: a2 += a3;", "addu   x 4"),
       ("sw     v1, 16(a0)", "SW(r4 + 16, r3);", "sw     v1, 16(t0)"))


ROW_T = 1.7


def row_now(lt):
    return one_by_one(lt, ROW_T, 5)[0]


def t_recomp(i, t, lt, pct):
    gap, u = i % 2, (t * 0.5 + i / N) % 1.0
    row = row_now(lt)
    x = mix(232, 270, u) + gap * 238
    lane = (i // 2) % 3 - 1
    return x, 84 + row * 27 + lane * 7, 5.5, (ORANGE, GREEN)[gap], fade(u, 0.3, 0.7) if i % 10 < 4 else 0, 0


CALLS = (("sceCdRead", "sceIoRead", "disc", BLUE), ("scePadRead", "sceCtrlReadBuffer", "pad", ORANGE),
         ("sceGsSyncV", "sceDisplayWaitVblank", "frame", GREEN), ("sceMcWrite", "SAVEDATA", "card", YELLOW))


def t_hle(i, t, lt, pct):
    n, k = i % 4, i // 4
    u = (t * 0.2 + k / 15 + n * 0.21) % 1.0
    lane = 78 + n * 38
    x = mix(222, 498, u)
    inside = smooth((x - 300) / 30) * smooth((420 - x) / 30)
    y = lane + (8 * math.sin(u * 30) * inside)
    return x, y, 9 + 2 * inside, mixc(CALLS[n][3], WHITE, 0.45 * inside), fade(u, 0.08, 0.92), 180 * inside


def t_me(i, t, lt, pct):                                                    # data handed from chip to chip
    n, k = i % 3, i // 3
    u = (t * 0.5 + k / 20) % 1.0
    x = 156 + ((k * 137 + n * 61) % 500)
    y0, y1 = ((92, 126), (152, 186), (152, 186))[n]
    return x, mix(y0, y1, smooth(u)), 7, (BLUE, ORANGE, ORANGE)[n], 0.8 * math.sin(math.pi * u), 90 * u


def t_ge(i, t, lt, pct):
    n, k = i % 3, i // 3
    u = (t * 0.45 + k / 20) % 1.0
    a, b = ((184, 232), (338, 388), (474, 510))[n]
    lane = k % 4 - 1.5
    return mix(a, b, u), 126 + lane * 12, 8, (BLUE, ORANGE, GREEN)[n], fade(u, 0.25, 0.75), 0


def t_memory(i, t, lt, pct):
    u = (t * 0.13 + ((i * 7) % N) / N) % 1.0
    x0, y0 = grid(i, 6, 78, 70, 19, 14)
    x1, y1 = grid(i, 6, 445, 70, 19, 14)
    k = smooth((u - 0.4) / 0.2)
    return (mix(x0, x1, k), mix(y0, y1, k) - 34 * math.sin(math.pi * k), 11, mixc(BLUE, CYAN, k),
            smooth(u / 0.08) * smooth((1 - u) / 0.08), 0)


PARTS = (("PARAM.SFO", "title", YELLOW), ("ICON0.PNG", "icon", CYAN), ("PIC1.PNG", "back", ORANGE), ("SND0.AT3", "music", RED),
         ("DATA.PSP", "prog", GREEN))


def t_eboot(i, t, lt, pct):
    n, k = i % 6, i // 6
    u = (t * 0.36 + k / 10) % 1.0
    if n == 5:                                                              # the finished file goes to the card
        return mix(446, 520, u), 130 + (k % 3 - 1) * 9, 7, GREEN, fade(u, 0.25, 0.75), 0
    return mix(208, 312, u), mix(52 + n * 38, 66 + n * 31, smooth(u)), 8, PARTS[n][2], fade(u, 0.15, 0.85), 0


WIDE_ROW = 4                                # the one instruction in the picture that really needs 64 bits


def width_cut(lt, row):
    return span(lt, 1.5 + row * 0.85, 2.2 + row * 0.85)


def t_width(i, t, lt, pct):
    row, b = divmod(i, 8)
    if row > 6:
        return 360, 130, 4, DIM, 0, 0
    k = width_cut(lt, row)
    x, y = 226 + b * 28 + (12 if b > 3 else 0), 54 + row * 26
    if row == WIDE_ROW:
        return x, y, 18, mixc(DIM, ORANGE, 0.45 + 0.55 * k), 1, 0
    if b < 4:                                                               # the upper half: nobody reads it
        return x - 16 * k, y, 18 - 12 * k, DIM, 1 - k, -60 * k
    return x, y, 18, mixc(DIM, GREEN, 0.45 + 0.55 * k), 1, 0


LANES = 8


def t_cores(i, t, lt, pct):
    n, k = i % LANES, i // LANES
    u = (t * (0.085 + 0.05 * RND[n][0]) + k / 8 + RND[n][1]) % 1.0
    y0, y1 = 130 + (n - 3.5) * 9, 53 + n * 22
    if u < 0.2:
        q = u / 0.2
        return mix(140, 262, q), mix(y0, y1, smooth(q)), 11, ORANGE, smooth(q / 0.3), 0
    if u < 0.8:
        q = (u - 0.2) / 0.6
        return mix(262, 478, q), y1, 11, mixc(ORANGE, GREEN, smooth((q - 0.3) / 0.4)), 1, 180 * smooth((q - 0.3) / 0.4)
    q = (u - 0.8) / 0.2
    return mix(478, 590, q), mix(y1, y0, smooth(q)), 11, GREEN, smooth((1 - q) / 0.3), 180


CAR = (280, 112)


def t_stream(i, t, lt, pct):
    c, r = i % 12, i // 12
    x, y = (c * 38 - t * 30) % 456 + 46, 58 + r * 36
    near = smooth((88 - math.hypot(x - CAR[0], y - CAR[1])) / 24)          # only this circle is in memory
    edge = smooth((x - 58) / 26) * smooth((496 - x) / 26)
    return x, y, mix(8, 25, near), mixc(DIM, CAST[(i * 7 + r) % 6], near), edge * mix(0.55, 1, near), 0


def t_sound(i, t, lt, pct):
    if i >= 48:                                                             # what goes into ME
        u = (t * 0.55 + i / 12) % 1.0
        return mix(232, 300, u), 130 + ((i % 4) - 1.5) * 14 * (1 - 0.6 * u), 7, CYAN, fade(u, 0.3, 0.7), 0
    c, r = i % 8, i // 8
    a, b, d = RND[i]
    loud = max(0.0, math.sin(t * (1.6 + 3 * a) + 6 * b)) * (0.35 + 0.65 * d)
    return 64 + c * 22, 75 + r * 22, 7 + 11 * loud, mixc(DIM, CAST[i % 6], 0.25 + loud), 1, 0


def round_at(a):
    return 360 + 236 * math.cos(a), 130 + 80 * math.sin(a)


def t_frame(i, t, lt, pct):
    x, y = round_at(t * 1.5 - i * 0.028)
    k = 1 - i / N
    return x, y, 4 + 9 * k, mixc(BLUE, CYAN, k), 0.15 + 0.85 * k * k, 0


SHUFFLE = list(range(N))
random.Random(3).shuffle(SHUFFLE)


def picture(c, r):                          # a tiny landscape, 10 x 6
    if r == 5:
        return QColor(64, 68, 96)
    if (c in (1, 2, 3) and r == 1) or (c == 2 and r in (2, 3, 4)) or (c in (0, 4) and r == 2):
        return GREEN if r < 3 and c != 2 or r == 1 else QColor(150, 100, 70)
    if c in (6, 7) and r in (2, 3):
        return YELLOW
    return (BLUE, QColor(120, 100, 190), QColor(190, 100, 150), ORANGE, QColor(225, 120, 70))[r]


def t_texture(i, t, lt, pct):
    c, r = i % 10, i // 10
    k = span(lt, 1.7 + i * 0.075, 2.8 + i * 0.075)
    x0, y0 = grid(SHUFFLE[i], 10, 59, 78, 22, 22)
    x1, y1 = grid(i, 10, 463, 78, 22, 22)
    return mix(x0, x1, k), mix(y0, y1, k) - 30 * math.sin(math.pi * k), 20, picture(c, r), 1, 0


HOUSES = ((30, 5, 16.0, 138), (12, 3, 27.0, 296), (6, 2, 40.0, 454), (2, 1, 62.0, 612))   # tiles, columns, tile size, x


def t_far(i, t, lt, pct):
    for n, (cnt, cols, z, x) in enumerate(HOUSES):
        if i < cnt:
            c, r = i % cols, i // cols
            lit = n < 2 and (c + r * 2) % 3 == 0
            base = (CYAN, mixc(CYAN, DIM, 0.3), mixc(CYAN, DIM, 0.6), mixc(CYAN, DIM, 0.85))[n]
            return x + (c - (cols - 1) / 2) * z, 170 - (r + 0.5) * z, z - 2, YELLOW if lit else mixc(base, BG0, 0.25), 1, 0
        i -= cnt
    return 612, 150, 4, DIM, 0, 0


BUTTON_T = 1.9
COMBOS = (("L2", "L", ORANGE, (370, 60)), ("R2", "R", YELLOW, (630, 60)), ("L3", "\u25b3", GREEN, (634, 104)),
          ("R3", "\u25cb", RED, (648, 118)), ("stick", "dpad", CYAN, (366, 118)))
SELECT = (560, 214)


def combo_now(lt):
    return one_by_one(lt, BUTTON_T, 5)[0]


def t_controls(i, t, lt, pct):
    n = combo_now(lt)
    c, (bx, by) = COMBOS[n][2], COMBOS[n][3]
    u = (t * 0.7 + (i // 2) / 14) % 1.0
    if i >= 28:
        return 292, 60 + n * 36, 4, c, 0, 0
    if i % 2:
        bx, by = SELECT
    return mix(286, bx, u), mix(58 + n * 38, by, smooth(u)), 7, c, fade(u, 0.15, 0.85) * 0.9, 0


def t_yours(i, t, lt, pct):
    u = (t * 0.26 + i / N) % 1.0
    if i % 2:
        return mix(296, 556, u), mix(74, 126, smooth(u)) - 16 * math.sin(math.pi * u), 9, BLUE, fade(u), 90 * u
    return mix(236, 556, u), mix(180, 140, smooth(u)) + 14 * math.sin(math.pi * u), 11, (ORANGE, GREEN, YELLOW)[i // 2 % 3], fade(u), 180 * u


# PSPBench: stock -> ARK "443" (both processors 333 -> 454 MHz, everything on their clock x1.37; the card 16.2 -> 18.6)
ARK_ROWS = (("CPU", BLUE, 333, 454), ("ME", ORANGE, 333, 454), ("GE", GREEN, 1.0, 1.37), ("Memory Stick", YELLOW, 16.2, 18.6))
ARK_IN = 2.3                                # seconds until it is plugged in


def ark_on(lt):
    return span(lt, ARK_IN, ARK_IN + 1.6)


def t_ark(i, t, lt, pct):
    n, k = i % 4, i // 4
    _name, c, a, b = ARK_ROWS[n]
    more = b / a - 1
    u = (t * 0.22 + max(0.0, lt - ARK_IN) * 0.22 * more * 2 + k / 15) % 1.0
    return mix(396, 382 + 170 * (1 + more * ark_on(lt)), u), 62 + n * 46, 10, c, fade(u, 0.1, 0.9), 0


def t_arkmem(i, t, lt, pct):                # a tile is a megabyte
    x, y = grid(i, 17, 152, 86, 26, 32)
    if i < 24:
        return x, y, 20, BLUE, 1, 0
    if i >= 51:
        return 594, 214, 4, CYAN, 0, 0
    k = clamp((lt - 2.2 - (i - 24) * 0.09) / 0.7)
    return x, mix(16, y, back(k)), 20, CYAN, smooth(k / 0.3), 0


LOAD_N, LOAD_S = 24, (8.0, 2.5)             # a 4x DVD: 5.28 MB/s; the Memory Stick in PSPBench: 16.2 MiB/s = 17.0 MB/s


def t_faster(i, t, lt, pct):                # the same piece of the game is loaded from both
    row, k = divmod(i, LOAD_N)
    if row > 1:
        return 660, 214, 4, GREEN, 0, 0
    u = clamp((lt - 1.0 - LOAD_S[row] * k / LOAD_N) / 0.8)
    x, y = 408 + k % 12 * 21, (70, 178)[row] + (k // 12 * 2 - 1) * 11
    return mix(160, x, smooth(u)), mix((70, 178)[row], y, smooth(u)), 17, (ORANGE, GREEN)[row], smooth(u / 0.25), 0


FPS = (30, 21)                              # the game's own cap and PS2RC (measured at 25 % / 25 %: 21.3 with ARK "443", 15.0 at 333 MHz)


def t_minus(i, t, lt, pct):                 # a tile is a frame; one second is shown in four
    row, k = divmod(i, 30)
    if row > 1:
        return 66, 214, 4, GREEN, 0, 0
    n = FPS[row]
    u = smooth((lt - 1.2 - 4.0 * k / n) / 0.35) if k < n else 0.0
    return 74 + k * 16.4, (84, 176)[row], 13 + 5 * math.sin(math.pi * u), mixc(DIM, (GREEN, ORANGE)[row], u), 0.35 + 0.65 * u, 0


def _way():                                 # the long way: up and down through every step
    pts, x, up = [(150, 170)], 150, True
    for _n in range(8):
        y = 132 if up else 208
        pts += [(x, y), (x + 52, y)]
        x, up = x + 52, not up
    pts += [(x, 170), (590, 170)]
    lens = [0.0]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        lens.append(lens[-1] + math.hypot(bx - ax, by - ay))
    return pts, lens


WAY, WAY_LEN = _way()


def t_detour(i, t, lt, pct):                # the same speed on both ways, one of them is longer
    if i < 14:
        u = (t * 110 / 440 + i / 14) % 1.0
        return mix(150, 590, u), 64, 11, GREEN, fade(u, 0.05, 0.95), 0
    if i >= 48:
        return 150, 170, 4, ORANGE, 0, 0
    d = (t * 110 / WAY_LEN[-1] + (i - 14) / 34) % 1.0 * WAY_LEN[-1]
    k = 0
    while k < len(WAY) - 2 and WAY_LEN[k + 1] < d:
        k += 1
    f = (d - WAY_LEN[k]) / (WAY_LEN[k + 1] - WAY_LEN[k])
    u = d / WAY_LEN[-1]
    return mix(WAY[k][0], WAY[k + 1][0], f), mix(WAY[k][1], WAY[k + 1][1], f), 11, ORANGE, fade(u, 0.03, 0.97), 0


def t_trade(i, t, lt, pct):                 # a frame of tiles around the winner of every row
    row, k = divmod(i, 6)
    if row > 3:
        return 360, 214, 4, GREEN, 0, 0
    u = smooth((lt - 1.2 - row * 1.5 - k * 0.05) / 0.5)
    x = 452 if row < 2 else 610
    return mix(300, x - 45 + k * 18, u), 74 + row * 40, 14, GREEN if row < 2 else ORANGE, u, 0


BUF_T = 1.7


def t_buffers(i, t, lt, pct):
    pic, k = divmod(i, 20)
    turn = lt / BUF_T + pic
    slot, f = int(turn) % 3, turn % 1.0
    go = smooth((f - 0.62) / 0.38)
    c, r = k % 5, k // 5
    x, y = 132 + slot * 228 + (c - 2) * 26, 128 + (r - 1.5) * 26
    full = (BLUE, mixc(BLUE, CYAN, 0.6), ORANGE, GREEN)[r] if (c, r) != (1 + (int(turn) // 3 + pic) % 3, 1) else YELLOW
    if slot == 2:                                                           # shown long enough: empty, back to the start
        return mix(x, x - 456, go), y + 74 * math.sin(math.pi * go) * 0.6, 23 - 12 * math.sin(math.pi * go), mixc(full, DIM, go), 1 - 0.75 * math.sin(math.pi * go), 0
    if slot == 0:
        full = mixc(DIM, full, smooth((f * 34 - k) / 1.5))                 # GE draws it line by line
    return x + 228 * go, y, 23, full, 1, 0


def t_reader(i, t, lt, pct):
    n, k = i % 2, i // 2
    u = (t * 0.42 + k / 30) % 1.0
    if n == 0:                                                              # comes in one lump, together with a slow frame
        u = (t * 0.42 + k / 150) % 1.0
    return mix(134, 246, u), mix(134 + (k % 3 - 1) * 10, (80, 184)[n] + (k % 3 - 1) * 8, smooth(u)), 9, (ORANGE, GREEN)[n], fade(u, 0.2, 0.8), 0


def t_idle(i, t, lt, pct):                                                  # dust in the background
    a, b, c = RND[i]
    return (a * 860 + t * (4 + 9 * c)) % 860 - 70, 14 + b * 210 + 5 * math.sin(t * 0.7 + i), 4 + 5 * c, CAST[i % 6], 0.22, 40 * t * (c - 0.5)


TILES = dict(width=t_width, cores=t_cores, stream=t_stream, sound=t_sound, frame=t_frame, texture=t_texture, far=t_far,
             controls=t_controls, yours=t_yours, ark=t_ark, arkmem=t_arkmem, faster=t_faster, minus=t_minus, detour=t_detour, trade=t_trade, buffers=t_buffers,
             reader=t_reader, idle=t_idle, eboot=t_eboot, chips=t_chips, recomp=t_recomp, hle=t_hle, me=t_me, ge=t_ge, memory=t_memory,
             disc=t_disc, read=t_read, scan=t_scan, translate=t_translate, modules=t_modules, compile=t_compile,
             pack=t_pack, copy=t_copy, movies=t_movies, verify=t_verify, done=t_done, error=t_error)


# --------------------------------------------------------------------- objects that live through several scenes
# scene -> {object: (x, y, scale, alpha)}; an object without a pose there stays where it was and fades

def actors(scene, t, lt):
    bob = 2.5 * math.sin(t * 1.7)
    if scene == "disc":
        x, y, r, flat = disc_pose(lt)
        gone = span(lt, 2.0, 3.0)
        return {"console": (mix(206, 170, gone), 168, 1, 1 - 0.55 * gone), "disc": (x, y, r / 84, span(lt, 0.4, 0.9))}
    return {
        "read": {"disc": (128, 134, 0.82, 1), "monitor": (580, 132 + bob, 1, 1)},
        "idle": {"console": (206, 168, 1, 1)}, "scan": {}, "modules": {}, "compile": {},
        "translate": {},
        "pack": {"box": (360, 134 + bob, 1, 1)},
        "copy": {"box": (150, 138 + bob, 0.86, 1), "stick": (572, 134, 1, 1)},
        "movies": {"stick": (596, 134, 1, 1)},
        "stream": {"stick": (622, 134, 1, 1)},
        "faster": {"disc": (102, 70, 0.52, 1), "stick": (102, 178, 0.68, 1)},
        "reader": {"stick": (88, 134, 1, 1)},
        "controls": {"psp": (500, 134, 1, 1)},
        "yours": {"disc": (178, 178, 0.55, 1), "box": (606, 134 + bob, 1.1, 1)},
        "verify": {"stick": (360, 134, 1.75, 1)},
        "done": {"psp": (360, 130 + bob * span(lt, 2, 3), 1, 1),
                 "stick": (mix(mix(360, 78, span(lt, 0, 0.6)), 196, span(lt, 0.65, 1.25)), 130, mix(1.75, 0.42, span(lt, 0, 0.6)),
                           1 - span(lt, 1.05, 1.3))},
    }.get(scene, {})


ORDER = ("console", "stick", "psp", "monitor", "box", "disc")            # back to front


class Film:
    """what is shown when, and the drawing"""

    def __init__(self, lang="en"):
        self.lang, self.explain, self.t = lang, True, 0.0
        self.start()
        self.show("idle")

    # ---- what the converter calls
    def start(self):
        self.scene = getattr(self, "scene", None)       # a second run blends over from the last picture
        self.prev = None
        self.lt = self.prev_lt = 0.0
        self.k = 1.0                        # the running blend, 0..1
        self.queue = []                     # scenes to come
        self.last = None                    # the scene of the converter's newest step
        self.pct, self.shown, self.prev_shown = None, None, None    # progress of the newest step / as drawn
        self.told, self.owned, self.own = 0, 0, {}      # explanations given / since the step's own scene / own scenes shown
        self.cast = None                    # the tiles as drawn: (x, y, size, colour, alpha, rotation)
        self.glide = [[0.0, 0.0] for _ in range(N)]

    def set_step(self, name):
        self._add(SCENE_OF.get(name, self.last or "disc"))

    def set_progress(self, name, f):
        if SCENE_OF.get(name) == self.last and self.last in COUNTED:
            self.pct = None if f is None else clamp(f)

    def finish(self):
        self._add("done")

    def fail(self):
        self.last, self.queue = "error", ["error"]

    def show(self, scene):
        """at once, without a blend"""
        self.scene, self.last, self.queue, self.prev, self.lt, self.k, self.cast = scene, scene, [], None, 0.0, 1.0, None

    def catch_up(self):
        """the window came back to this page: go on with what happens now"""
        self.queue = self.queue[-1:]

    def _add(self, scene):
        if scene != self.last:
            self.last, self.pct = scene, None
            self.queue.append(scene)

    # ---- time
    def _next(self):
        """the scene that may follow now, or None"""
        if "error" in self.queue:
            return "error"
        if self.scene == "idle":
            return self.queue[0] if self.queue else None
        if self.lt < DUR.get(self.scene, 0) or self.scene in COUNTED and self.scene != self.last and (self.shown or 0) < 0.985:
            return None
        if self.queue:
            return self.queue[0]
        if not self.explain or self.last not in LONG:
            return self.last if self.last != self.scene and (self.scene in EXPLAIN or self.scene in EXTRA) else None
        if self.scene in EXPLAIN and self.owned >= 2:           # two explanations, then the step itself again
            own = OWN.get(self.last, (self.last,))
            return own[self.own.get(self.last, 0) % len(own)]
        return EXPLAIN[self.told % len(EXPLAIN)]

    def advance(self, dt):
        self.t += dt
        self.lt += dt
        if self.prev not in ("chips", "recomp", "controls", "buffers"):        # these would start over while they fade
            self.prev_lt += dt
        if self.k < 1:
            self.k = min(1.0, self.k + dt / BLEND)
        else:
            new = self._next()
            if new is not None and new != self.scene:
                if self.queue and new == self.queue[0]:
                    self.queue.pop(0)
                if new in EXPLAIN:
                    self.told, self.owned = self.told + 1, self.owned + 1
                else:
                    self.owned = 0
                    self.own[self.last] = self.own.get(self.last, 0) + 1
                self.prev, self.prev_lt, self.scene, self.lt, self.k = self.scene, self.lt, new, 0.0, 0.0
                self.prev_shown, self.shown = self.shown, None
        if self.scene in COUNTED:
            goal = self.pct if self.scene == self.last else clamp((self.lt - 0.6) / (DUR[self.scene] - 1.8))
            if self.shown is None or goal is None:             # no count yet: empty, never filled and emptied again
                self.shown = goal or 0.0
            else:
                self.shown += max(0.0, goal - self.shown) * min(1, dt * 5)
        self.cast = self._place(dt)

    def _place(self, dt):
        """the tiles of this moment. A flow starts a tile again at its beginning; in the middle of a blend that would be
        a visible jump, so the jump is taken back and glides away"""
        old, was, out = self.prev if self.k < 1 else None, self.cast, []
        tiles = TILES[self.scene]
        for i in range(N):
            x, y, z, c, a, r = tiles(i, self.t, self.lt, self.shown)
            if old:
                x0, y0, z0, c0, a0, r0 = TILES[old](i, self.t, self.prev_lt, self.prev_shown)
                d = RND[i][2] * 0.35                                        # not all at once
                q = smooth((self.k - d) / 0.65)
                arc = math.sin(math.pi * q) * (RND[i][0] - 0.5) * 70
                # a tile that is between two rounds of a flow is invisible there: let it show up while travelling
                x, y, z, r = mix(x0, x, q), mix(y0, y, q) + arc, mix(z0, z, q), mix(r0, r, q)
                c, a = mixc(c0, c, q), max(mix(a0, a, q), 0.85 * math.sin(math.pi * q) * max(a0, a))
            g = self.glide[i]
            if was and dt > 0:
                if min(a, was[i][4]) > 0.04:
                    jx, jy = was[i][0] - x - g[0], was[i][1] - y - g[1]
                    if math.hypot(jx, jy) > 1600 * dt + 12:
                        g[0] += jx
                        g[1] += jy
                far = math.hypot(g[0], g[1])                                # two glides may add up: a speed limit
                q = max(math.exp(-2.8 * dt), 1 - 1100 * dt / far) if far > 1 else math.exp(-2.8 * dt)
                g[0] *= q
                g[1] *= q
            else:
                g[0] = g[1] = 0.0
            out.append((x + g[0], y + g[1], z, c, a, r))
        return out

    # ---- drawing
    @staticmethod
    def _backdrop(p, w, h, s):
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, BG1)
        g.setColorAt(1, BG0)
        p.fillRect(QRectF(0, 0, w, h), g)
        p.translate((w - W * s) / 2, (h - H * s) / 2)
        p.scale(s, s)
        p.setPen(QPen(GRID, 1))
        for x in range(-600, 1400, 24):
            p.drawLine(QPointF(x, -400), QPointF(x, 700))
        for y in range(-408, 700, 24):
            p.drawLine(QPointF(-600, y), QPointF(1400, y))

    def render_to(self, p, w, h):
        p.setRenderHint(QPainter.Antialiasing, True)
        s = min(w / W, h / H)
        if getattr(self, "_back", None) is None or self._back[0] != (w, h):     # the same in every frame: drawn once
            im = QImage(int(math.ceil(w)), int(math.ceil(h)), QImage.Format_RGB32)
            q = QPainter(im)
            q.setRenderHint(QPainter.Antialiasing, True)
            self._backdrop(q, w, h, s)
            q.end()
            self._back = ((w, h), im)
        p.drawImage(0, 0, self._back[1])
        p.translate((w - W * s) / 2, (h - H * s) / 2)
        p.scale(s, s)
        if self.scene is None:
            return
        k = smooth(self.k)
        old = self.prev if self.k < 1 else None
        if old:
            self._props(p, old, self.prev_lt, 1 - smooth(self.k / 0.55), -46 * k, self.prev_shown, True)
        self._props(p, self.scene, self.lt, smooth((self.k - 0.35) / 0.65) if old else 1, 46 * (1 - k) if old else 0,
                    self.shown, True)
        self._actors(p, old, k)
        for x, y, z, c, a, r in self.cast or self._place(0):
            if a <= 0.01 or z <= 0.3:
                continue
            p.save()
            p.translate(x, y)
            p.rotate(r)
            p.setOpacity(clamp(a))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(-z / 2, -z / 2, z, z), z * 0.2, z * 0.2)
            p.setBrush(QColor(255, 255, 255, 46))
            p.drawRoundedRect(QRectF(-z / 2, -z / 2, z, z * 0.38), z * 0.2, z * 0.2)
            p.restore()
        p.setOpacity(1)
        self._caption(p, old)
        if old:
            self._props(p, old, self.prev_lt, 1 - smooth(self.k / 0.55), -46 * k, self.prev_shown, False)
        self._props(p, self.scene, self.lt, smooth((self.k - 0.35) / 0.65) if old else 1, 46 * (1 - k) if old else 0,
                    self.shown, False)

    def _actors(self, p, old, k):
        now = actors(self.scene, self.t, self.lt)
        was = actors(old, self.t, self.prev_lt) if old else now
        for name in ORDER:
            a, b = was.get(name), now.get(name)
            if not a and not b:
                continue
            if a and b:
                x, y, s, al = (mix(m, n, k) for m, n in zip(a, b))
            elif b:
                x, y, s, al = b[0], b[1] + 34 * (1 - back((self.k - 0.3) / 0.7)), b[2], b[3] * smooth((self.k - 0.3) / 0.6)
            else:
                x, y, s, al = a[0], a[1] + 30 * k, a[2] * (1 - 0.12 * k), a[3] * (1 - smooth(self.k / 0.6))
            if al <= 0.01:
                continue
            p.save()
            p.translate(x, y)
            p.scale(s, s)
            p.setOpacity(clamp(al))
            getattr(self, "_a_" + name)(p)
            p.restore()

    def words(self, key):
        return TEXT.get(self.lang, TEXT["en"]).get(key) or TEXT["en"][key]

    def _caption(self, p, old):
        def one(scene, lt, a, dy):
            title, line = self.words(scene)
            p.setOpacity(clamp(a))
            self._text(p, 360, 256 + dy, title, 19, WHITE, 700)
            if scene == "chips":
                n, f = one_by_one(lt, ROUTE_T, 6)
                p.setOpacity(clamp(a) * smooth(f / 0.2) * (smooth((ROUTE_T - f) / 0.2) if n < 5 else 1))
                self._text(p, 360, 281 + dy, self.words("routes")[n], 14, mixc(ROUTES[n][2], WHITE, 0.35), 700)
            else:
                self._text(p, 360, 281 + dy, line, 14, QColor(150, 162, 192), 700, False)
        if old:
            one(old, self.prev_lt, 1 - smooth(self.k / 0.4), -8 * self.k)
        one(self.scene, self.lt, smooth((self.k - 0.45) / 0.55) if old else 1, 8 * (1 - self.k) if old else 0)
        p.setOpacity(1)

    # objects, drawn around (0, 0)
    def _pen(self, c, w=2.6):
        q = QPen(c, w)
        q.setCapStyle(Qt.RoundCap)
        q.setJoinStyle(Qt.RoundJoin)
        return q

    def _a_console(self, p):                # a plain console with a front tray
        lt = self.lt if self.scene == "disc" else 9
        out = span(lt, 0.15, 0.75) - span(lt, 1.6, 2.2)
        p.setPen(self._pen(BLUE))
        p.setBrush(BODY)
        if out > 0.01:
            p.drawRoundedRect(QRectF(-44, -20, 88, 8 + 14 * out), 4, 4)
        p.drawRoundedRect(QRectF(-92, -8, 184, 52), 5, 5)
        p.setPen(self._pen(DIM, 2))
        for y in (6, 14, 22, 30):
            p.drawLine(QPointF(-80, y), QPointF(-8, y))
        p.drawRoundedRect(QRectF(8, 6, 58, 8), 2, 2)
        p.setPen(Qt.NoPen)
        p.setBrush(GREEN if math.sin(self.t * 5) > -0.3 else DIM)
        p.drawEllipse(QPointF(78, 32), 3, 3)
        p.setBrush(DIM)
        p.drawRoundedRect(QRectF(8, 24, 24, 9), 2, 2)
        p.drawRoundedRect(QRectF(38, 24, 24, 9), 2, 2)
        self._text(p, 0, 60, "PS2", 15, BLUE)

    def _a_disc(self, p):
        flat = disc_pose(self.lt)[3] if self.scene == "disc" else 1.0
        p.scale(1, flat)
        p.setPen(self._pen(BLUE, 3))
        p.setBrush(QColor(24, 34, 62))
        p.drawEllipse(QPointF(0, 0), 84, 84)
        p.save()
        p.rotate(math.degrees(self.t * 1.5))
        p.setPen(Qt.NoPen)
        for a, c in ((0, CYAN), (180, BLUE)):
            q = QColor(c)
            q.setAlpha(46)
            p.setBrush(q)
            p.drawPie(QRectF(-81, -81, 162, 162), a * 16, 38 * 16)
        p.restore()
        p.setPen(self._pen(BLUE, 2))
        p.setBrush(BG0)
        p.drawEllipse(QPointF(0, 0), 25, 25)
        p.drawEllipse(QPointF(0, 0), 10, 10)
        if self.scene != "disc":            # a real disc shows its data only as rings once the tiles left it
            p.setBrush(Qt.NoBrush)
            p.setPen(self._pen(QColor(70, 120, 220, 90), 1.4))
            for r in (40, 54, 68):
                p.drawEllipse(QPointF(0, 0), r, r)

    def _a_monitor(self, p):
        p.setPen(self._pen(ORANGE))
        p.setBrush(BODY)
        p.drawLine(QPointF(0, 50), QPointF(0, 66))
        p.drawLine(QPointF(-26, 67), QPointF(26, 67))
        p.drawRoundedRect(QRectF(-66, -50, 132, 100), 7, 7)
        p.setPen(Qt.NoPen)
        for r in range(6):                  # files that pile up in rows, scrolling
            y = -38 + ((r * 14 - self.t * 16) % 84)
            w = 46 + 50 * RND[int((r * 14 - self.t * 16) // 84) * 7 % N + r - N][0]
            p.setBrush(CAST[r])
            e = clamp(min(y + 40, 38 - y) / 10)
            p.save()
            p.setOpacity(p.opacity() * e)
            p.drawRoundedRect(QRectF(-54, y, 7, 7), 1.5, 1.5)
            p.setBrush(DIM)
            p.drawRoundedRect(QRectF(-41, y, w, 7), 2, 2)
            p.restore()

    def _a_box(self, p):                    # the program package
        pulse = 1 + 0.02 * math.sin(self.t * 5)
        p.scale(pulse, pulse)
        p.setPen(self._pen(GREEN))
        p.setBrush(BODY)
        top = QPolygonF([QPointF(0, -58), QPointF(54, -32), QPointF(0, -6), QPointF(-54, -32)])
        p.drawPolygon(QPolygonF([QPointF(-54, -32), QPointF(0, -6), QPointF(0, 52), QPointF(-54, 26)]))
        p.setBrush(QColor(24, 48, 52))
        p.drawPolygon(QPolygonF([QPointF(54, -32), QPointF(0, -6), QPointF(0, 52), QPointF(54, 26)]))
        p.setBrush(QColor(38, 66, 70))
        p.drawPolygon(top)
        p.setPen(self._pen(YELLOW, 3))
        p.drawLine(QPointF(-27, -45), QPointF(27, -19))
        p.drawLine(QPointF(27, -19), QPointF(27, 2))
        if self.scene == "copy":
            self._text(p, 0, 68, "EBOOT.PBP", 14, GREEN)

    def _a_stick(self, p):                  # a memory stick; fills with the copy's progress
        path = QPainterPath()
        path.moveTo(-24, -58)
        path.lineTo(34, -58)
        path.lineTo(34, 58)
        path.lineTo(-34, 58)
        path.lineTo(-34, -46)
        path.closeSubpath()
        p.setPen(self._pen(ORANGE))
        p.setBrush(BODY)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(YELLOW)
        for k in range(6):
            p.drawRoundedRect(QRectF(-20 + k * 8.6, -52, 5, 14), 1, 1)
        full = ("copy", "movies")
        bars = 1 if self.scene in full else 1 - smooth(self.k * 2) if self.prev in full and self.k < 1 else 0
        if bars > 0:
            p.setOpacity(p.opacity() * bars)
            f = self.shown if self.scene == "copy" else 1.0
            for k in range(6):
                lit = clamp(f * 6 - k) if f is not None else 0.5 + 0.5 * math.sin(self.t * 3 - k * 0.8)
                p.setBrush(mixc(DIM, GREEN, lit))
                p.drawRoundedRect(QRectF(-24, 44 - k * 13, 48, 8), 2, 2)

    def _a_psp(self, p):
        lt = self.lt if self.scene in ("done", "controls") else self.prev_lt
        on = span(lt, 1.5, 2.2)
        p.setPen(self._pen(BLUE, 3))
        p.setBrush(BODY)
        p.drawRoundedRect(QRectF(-166, -66, 332, 132), 52, 52)
        p.setPen(self._pen(DIM, 2))
        for x, y in ((-134, -28), (-134, -4), (-146, -16), (-122, -16)):      # d-pad
            p.drawRoundedRect(QRectF(x - 5, y - 5, 10, 10), 2, 2)
        p.drawEllipse(QPointF(-134, 28), 10, 10)
        for x, y, c in ((134, -30, GREEN), (134, -2, BLUE), (120, -16, CYAN), (148, -16, ORANGE)):
            p.setPen(self._pen(mixc(DIM, c, on), 2))
            p.drawEllipse(QPointF(x, y), 6, 6)
        p.setPen(self._pen(mixc(DIM, BLUE, on), 2))
        scr = QRectF(-104, -54, 208, 108)
        p.setBrush(QColor(8, 10, 18))
        p.drawRect(scr)
        if on <= 0:
            return
        p.save()
        p.setClipRect(QRectF(-103, mix(0, -53, on), 206, mix(0, 106, on)))
        self._city(p)
        p.restore()

    def _city(self, p):                     # an evening drive, made of the same blocks
        t = self.t
        g = QLinearGradient(0, -54, 0, 16)
        g.setColorAt(0, QColor(44, 48, 104))
        g.setColorAt(0.6, QColor(190, 96, 96))
        g.setColorAt(1, QColor(246, 176, 92))
        p.fillRect(QRectF(-104, -54, 208, 72), g)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 222, 140))
        p.drawEllipse(QPointF(34, 4), 17, 17)
        for layer, (v, c, base, hh) in enumerate(((7, QColor(92, 62, 104), 17, 26), (17, QColor(40, 40, 74), 18, 36))):
            n = 12
            for i in range(n):
                x = (i * 24 - t * v) % (n * 24) - 136
                hgt = hh * (0.45 + 0.75 * RND[i + layer * 14][0])
                p.setBrush(c)
                p.drawRect(QRectF(x, base - hgt, 19, hgt + 2))
                if layer:
                    for w in range(int(hgt // 9)):
                        p.setBrush(YELLOW if RND[(i * 5 + w) % N][1] > 0.45 else QColor(62, 62, 100))
                        p.drawRect(QRectF(x + 4, base - hgt + 5 + w * 8, 3.4, 3.4))
                        p.drawRect(QRectF(x + 11, base - hgt + 5 + w * 8, 3.4, 3.4))
        p.fillRect(QRectF(-104, 18, 208, 40), QColor(34, 36, 54))
        p.setBrush(QColor(200, 204, 220))
        for i in range(8):
            p.drawRect(QRectF((i * 34 - t * 95) % 272 - 138, 38, 17, 2.6))
        for i in range(3):                  # palms at the roadside
            x = (i * 104 - t * 58) % 312 - 156
            p.setPen(self._pen(QColor(24, 26, 46), 3))
            p.drawLine(QPointF(x, 22), QPointF(x + 3, -16))
            for a in (-160, -125, -55, -20, 15, 165):
                q = math.radians(a)
                p.drawLine(QPointF(x + 3, -16), QPointF(x + 3 + 14 * math.cos(q), -16 + 11 * math.sin(q) + 3))
            p.setPen(Qt.NoPen)
        y = 30 + 0.7 * math.sin(t * 11)     # the car
        p.setBrush(CYAN)
        p.drawRoundedRect(QRectF(-44, y - 6, 46, 10), 3, 3)
        p.drawPolygon(QPolygonF([QPointF(-35, y - 6), QPointF(-29, y - 14), QPointF(-13, y - 14), QPointF(-5, y - 6)]))
        p.setBrush(QColor(22, 40, 66))
        p.drawPolygon(QPolygonF([QPointF(-31, y - 7), QPointF(-27, y - 12), QPointF(-15, y - 12), QPointF(-9, y - 7)]))
        p.setBrush(QColor(255, 236, 170, 70))
        p.drawPolygon(QPolygonF([QPointF(2, y - 3), QPointF(44, y - 9), QPointF(44, y + 9), QPointF(2, y)]))
        for x in (-34, -9):
            p.setBrush(QColor(12, 14, 24))
            p.drawEllipse(QPointF(x, y + 5), 5, 5)
            p.setBrush(WHITE)
            p.drawEllipse(QPointF(x, y + 5), 2, 2)

    # ---- things that belong to one scene only; behind = drawn under the tiles
    def _props(self, p, scene, lt, a, dx, pct, behind):
        f = getattr(self, "_p_" + scene, None)
        if f is None or a <= 0.01:
            return
        p.save()
        p.translate(dx, 0)
        p.setOpacity(clamp(a))
        f(p, lt, pct, behind)
        p.restore()

    def _text(self, p, x, y, s, size, c, w=200, bold=True, mono=False, left=False):
        """centred on (x, y); left: starts at x. Shrinks to fit w"""
        f = QFont("Consolas" if mono else "Segoe UI")
        f.setPixelSize(size)
        f.setBold(bold)
        p.setFont(f)
        p.setPen(c)
        box = QRectF(x if left else x - w / 2, y - 30, w, 60)
        real = p.fontMetrics().horizontalAdvance(s)
        if real > w:
            p.save()
            p.translate(box.center() if not left else QPointF(x, y))
            p.scale(w / real, w / real)
            p.drawText(QRectF(0 if left else -real, -30, real * (1 if left else 2) + 4, 60),
                       (Qt.AlignLeft if left else Qt.AlignHCenter) | Qt.AlignVCenter, s)
            p.restore()
        else:
            p.drawText(box, (Qt.AlignLeft if left else Qt.AlignHCenter) | Qt.AlignVCenter, s)

    def _card(self, p, x, y, w, h, c, name=None, sub=None, on=1.0, fill=0.0):
        p.setPen(self._pen(mixc(DIM, c, on), 2.4))
        p.setBrush(mixc(BODY, c, fill))
        p.drawRoundedRect(QRectF(x, y, w, h), 7, 7)
        if name:
            self._text(p, x + w / 2, y + h / 2 - (8 if sub else 0), name, 17, mixc(QColor(150, 162, 192), WHITE, on), w - 8)
        if sub:
            self._text(p, x + w / 2, y + h / 2 + 11, sub, 11, QColor(140, 152, 184), w - 10, False)

    def _p_chips(self, p, lt, pct, behind):
        if not behind:
            return
        n = route_now(lt)
        a, b, c = ROUTES[n]
        for x, w, name, col in ((34, 218, "PS2", BLUE), (468, 218, "PSP", GREEN)):
            p.setPen(self._pen(mixc(DIM, col, 0.5), 2))
            p.setBrush(QColor(20, 27, 44))
            p.drawRoundedRect(QRectF(x, 36, w, 188), 10, 10)
            self._text(p, x + w / 2, 21, name, 18, col)
        subs = {"Allegrex": "333 MHz", "ME": "333 MHz"}
        for box, hit in ((PS2_CHIPS, a), (PSP_CHIPS, b)):
            for name, (x, y, w, h) in box.items():
                on = name == hit
                self._card(p, x, y, w, h, c if on else BLUE, name, subs.get(name), 1.0 if on else 0.25, 0.2 if on else 0)
        p.setBrush(Qt.NoBrush)
        for k in range(6):
            q = QColor(ROUTES[k][2])
            q.setAlpha(120 if k == n else 26)
            p.setPen(self._pen(q, 2.4 if k == n else 1.4))
            p.drawPolyline(QPolygonF([QPointF(*route(k, j / 24)) for j in range(25)]))

    def _p_recomp(self, p, lt, pct, behind):
        if not behind:
            return
        row, f = one_by_one(lt, ROW_T, 5)
        y = 84 + 27 * mix(max(0, row - 1), row, smooth(f / 0.35))
        for n, (x, name, sub, c) in enumerate(((32, "EE", "MIPS R5900", ORANGE), (270, "C", "PS2RC", BLUE), (508, "Allegrex", "psp-gcc", GREEN))):
            self._card(p, x, 28, 200 if n != 1 else 200, 190, c)
            self._text(p, x + 12, 46, name, 16, c, 90, left=True)
            self._text(p, x + 150, 46, sub, 11, QColor(140, 152, 184), 90, False)
            p.setPen(Qt.NoPen)
            hi = QColor(c)
            hi.setAlpha(46)
            p.setBrush(hi)
            p.drawRoundedRect(QRectF(x + 5, y - 12, 190, 24), 4, 4)
            for k, line in enumerate(ASM):
                self._text(p, x + 13, 84 + k * 27, line[n], 14, WHITE if k == row else QColor(118, 130, 164), 180, False, True, True)

    def _p_hle(self, p, lt, pct, behind):
        w = self.words("w")
        if behind:
            self._card(p, 34, 48, 184, 172, BLUE)
            self._card(p, 502, 48, 184, 172, GREEN)
            self._text(p, 126, 32, "%s: %s" % (w["game"], w["ps2call"]), 14, BLUE)
            self._text(p, 594, 32, w["psp"], 14, GREEN)
            for n, (a, b, what, c) in enumerate(CALLS):
                y = 78 + n * 38
                self._text(p, 126, y - 5, a, 14, mixc(c, WHITE, 0.4), 172, True, True)
                self._text(p, 126, y + 10, w[what], 11, QColor(140, 152, 184), 172, False)
                self._text(p, 594, y, b, 14, mixc(c, WHITE, 0.4), 172, True, True)
            return
        c = QColor(24, 32, 54, 150)
        p.setPen(self._pen(CYAN, 3))
        p.setBrush(c)
        p.drawRoundedRect(QRectF(302, 48, 116, 172), 12, 12)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(16, 22, 38, 215))
        p.drawRoundedRect(QRectF(322, 116, 76, 34), 6, 6)
        self._text(p, 360, 133, "HLE", 25, CYAN)

    def _p_me(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        lanes = (("Allegrex", BLUE, 66, ((w["logic"], 104), (w["anim"], 62), (w["cmds"], 50))),
                 ("ME", ORANGE, 126, ((w["sound"], 62), (w["geo"], 96), (w["sound"], 58))),
                 ("GE", GREEN, 186, ((w["draw"], 176), ("", 40))))
        per = 216.0 + 8
        run = self.t * 46
        p.save()
        p.setClipRect(QRectF(140, 20, 546, 210))
        p.setPen(self._pen(QColor(255, 255, 255, 46), 1.4))
        for k in range(-1, 5):
            x = 140 + (k * per - run) % (6 * per) - per
            p.drawLine(QPointF(x, 34), QPointF(x, 214))
        for n, (_name, c, y, parts) in enumerate(lanes):
            shift = (0, 70, 120)[n]
            for k in range(6):
                x = 140 + (k * per - run + shift) % (6 * per) - per
                for j, (text, wd) in enumerate(parts):
                    if text:
                        near = smooth(1 - abs(x + wd / 2 - 420) / (wd / 2 + 26))
                        p.setPen(self._pen(mixc(DIM, c, 0.55 + 0.45 * near), 2))
                        p.setBrush(mixc(BODY, c, 0.12 + 0.3 * near))
                        p.drawRoundedRect(QRectF(x + 2, y - 17, wd - 4, 34), 5, 5)
                        self._text(p, x + wd / 2, y, text, 13, WHITE, wd - 10, False)
                    x += wd
        p.restore()
        for name, c, y, _parts in lanes:
            self._card(p, 34, y - 20, 98, 40, c, name, None, 1.0, 0.18)
        p.setPen(self._pen(YELLOW, 2))
        p.drawLine(QPointF(420, 32), QPointF(420, 214))
        self._text(p, 420, 20, w["now"], 12, YELLOW)

    def _ball(self, p, x, y, size, a, filled):
        """a low polygon ball: wire or shaded"""
        ring, pts = 9, []
        for v in range(1, 5):
            for h in range(ring):
                la, lo = math.pi * v / 5, 2 * math.pi * h / ring + a
                pts.append((math.sin(la) * math.cos(lo), -math.cos(la), math.sin(la) * math.sin(lo)))
        pts += [(0, -1, 0), (0, 1, 0)]
        tri = []
        for h in range(ring):
            g = (h + 1) % ring
            tri += [(4 * ring, h, g), (4 * ring + 1, 3 * ring + h, 3 * ring + g)]
            for v in range(3):
                m, n = v * ring, (v + 1) * ring
                tri += [(m + h, m + g, n + g), (m + h, n + g, n + h)]
        t = math.radians(20)
        q = [(px, py * math.cos(t) - pz * math.sin(t), py * math.sin(t) + pz * math.cos(t)) for px, py, pz in pts]
        for n, (i, j, k) in enumerate(sorted(tri, key=lambda f: sum(q[m][2] for m in f))):
            mid = [sum(q[m][d] for m in (i, j, k)) / 3 for d in range(3)]
            if mid[2] < -0.02:
                continue
            poly = QPolygonF([QPointF(x + size * q[m][0], y + size * q[m][1]) for m in (i, j, k)])
            if filled:
                light = clamp(0.25 + 0.75 * (mid[0] * -0.5 + mid[1] * -0.55 + mid[2] * 0.67))
                c = mixc(QColor(30, 60, 90), QColor(120, 235, 200), light)
                p.setPen(QPen(c, 0.7))
                p.setBrush(c)
            else:
                p.setPen(self._pen(BLUE, 1.3))
                p.setBrush(QColor(70, 120, 220, 24))
            p.drawPolygon(poly)

    def _p_ge(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        g = QColor(150, 162, 192)
        self._ball(p, 108, 126, 62, self.t * 0.7, False)
        self._text(p, 108, 212, w["model"], 13, g)
        self._card(p, 236, 52, 98, 146, ORANGE)
        p.save()
        p.setClipRect(QRectF(238, 56, 94, 138))
        run = self.t * 30
        names = ("VTYPE", "VADDR", "TEX", "CLUT", "PRIM", "PRIM", "VADDR", "PRIM")
        for k in range(8):
            y = 54 + (k * 21 - run) % 168 - 10
            self._text(p, 285, y, names[k], 14, YELLOW if names[k] == "PRIM" else WHITE, 90, False, True)
        p.restore()
        self._text(p, 285, 212, w["list"], 13, g)
        pulse = 0.5 + 0.5 * math.sin(self.t * 6)
        p.setPen(Qt.NoPen)
        p.setBrush(YELLOW)
        for k in range(5):
            for x in (384, 468):
                p.drawRoundedRect(QRectF(x, 94 + k * 14, 10, 6), 2, 2)
        self._card(p, 392, 86, 78, 78, GREEN, "GE", "166 MHz", 1.0, 0.12 + 0.18 * pulse)
        p.setPen(self._pen(BLUE, 3))
        p.setBrush(QColor(8, 10, 18))
        p.drawRoundedRect(QRectF(512, 72, 180, 104), 5, 5)
        p.save()
        p.setClipRect(QRectF(514, 74, 176, 100))
        sky = QLinearGradient(0, 74, 0, 174)
        sky.setColorAt(0, QColor(30, 36, 74))
        sky.setColorAt(1, QColor(80, 60, 104))
        p.fillRect(QRectF(514, 74, 176, 100), sky)
        self._ball(p, 602, 124, 44, self.t * 0.7, True)
        line = 74 + (self.t * 46) % 124
        p.setPen(self._pen(QColor(255, 255, 255, 70), 2))
        p.drawLine(QPointF(514, line), QPointF(690, line))
        p.restore()
        self._text(p, 602, 212, w["screen"] + " 480 \u00d7 272", 13, g)

    def _p_width(self, p, lt, pct, behind):
        w, grey = self.words("w"), QColor(140, 152, 184)
        if behind:
            self._card(p, 206, 34, 248, 192, BLUE, None, None, 0.4)
            self._text(p, 146, 20, "PS2", 16, BLUE)
            self._text(p, 556, 20, "PSP", 16, GREEN)
            self._text(p, 330, 20, "64 " + w["bit"], 13, grey)
            return
        for row, name in enumerate(("addu", "lw", "sll", "slt", "daddu", "and", "sw")):
            y, k = 54 + row * 26, width_cut(lt, row)
            self._text(p, 146, y, name, 15, WHITE, 90, False, True)
            if k > 0:
                o = p.opacity()
                p.setOpacity(o * k)
                wide = row == WIDE_ROW
                self._text(p, 556, y, "%d %s" % (64 if wide else 32, w["bit"]), 15, ORANGE if wide else GREEN, 120)
                p.setOpacity(o)

    def _p_cores(self, p, lt, pct, behind):
        w = self.words("w")
        if behind:
            self._text(p, 370, 28, w["core"], 13, QColor(150, 162, 192), 236)
            for n in range(LANES):
                y = 53 + n * 22
                self._card(p, 252, y - 9, 236, 18, CYAN, None, None, 0.5, 0.05)
            return
        for x, c, name in ((44, ORANGE, w["files"]), (578, GREEN, w["ready"])):
            for k in range(3):
                self._card(p, x + 8 - k * 4, 84 - k * 5 + 5, 90, 92, c, None, None, 0.7, 0.06)
            self._text(p, x + 45, 126, name, 15, WHITE, 84)

    def _p_stream(self, p, lt, pct, behind):
        if behind:
            self._card(p, 52, 34, 450, 192, BLUE, None, None, 0.4)
            return
        x, y = CAR
        q = QColor(CYAN)
        q.setAlpha(26)
        p.setBrush(q)
        p.setPen(self._pen(CYAN, 2))
        p.save()
        p.setClipRect(QRectF(53, 35, 448, 190))
        p.drawEllipse(QPointF(x, y), 74, 74)
        p.restore()
        p.setPen(Qt.NoPen)
        p.setBrush(WHITE)
        p.drawRoundedRect(QRectF(x - 13, y - 6, 26, 12), 4, 4)
        p.setBrush(QColor(22, 40, 66))
        p.drawRoundedRect(QRectF(x - 5, y - 4.5, 11, 9), 2, 2)
        o = p.opacity()
        for k in range(7):                                                  # pieces on their way from the stick
            u = (self.t * 0.45 + k / 7) % 1.0
            p.setOpacity(o * fade(u, 0.2, 0.8))
            p.setBrush(CAST[k % 6])
            px, py = mix(584, 356, u), mix(134, 112, u) - 34 * math.sin(math.pi * u) + (k % 3 - 1) * 9
            p.drawRoundedRect(QRectF(px - 5, py - 5, 10, 10), 2, 2)
        p.setOpacity(o)

    def _p_sound(self, p, lt, pct, behind):
        if not behind:
            return
        w, grey = self.words("w"), QColor(150, 162, 192)
        self._card(p, 46, 56, 190, 148, BLUE, None, None, 0.4)
        self._text(p, 141, 38, w["voices"], 14, grey)
        pulse = 0.5 + 0.5 * math.sin(self.t * 6)
        self._card(p, 306, 86, 98, 88, ORANGE, "ME", "333 MHz", 1.0, 0.12 + 0.15 * pulse)
        self._card(p, 470, 56, 204, 148, GREEN, None, None, 0.4)
        self._text(p, 572, 38, w["stereo"], 14, grey)
        for n, c in enumerate((GREEN, CYAN)):
            pts = []
            for k in range(97):
                v = k / 96
                a = self.t * 5 + k * 0.33 + n
                amp = (0.45 + 0.35 * math.sin(a * 0.21) + 0.2 * math.sin(a * 0.53 + n)) * math.sin(math.pi * v)
                pts.append(QPointF(478 + 188 * v, 94 + n * 72 + 26 * amp * math.sin(a)))
            p.setPen(self._pen(c, 2.2))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF(pts))
        for x in (416, 432, 448):
            p.setPen(Qt.NoPen)
            p.setBrush(mixc(DIM, GREEN, 0.5 + 0.5 * math.sin(self.t * 6 - x * 0.06)))
            p.drawRoundedRect(QRectF(x, 126, 9, 9), 2, 2)

    def _p_frame(self, p, lt, pct, behind):
        w = self.words("w")
        if behind:
            p.setPen(self._pen(DIM, 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(360, 130), 236, 80)
            return
        head = self.t * 1.5
        stops = ((w["pad"], BLUE), (w["logic"], CYAN), (w["anim"], ORANGE), (w["scene"], YELLOW), (w["sound"], RED), (w["pic"], GREEN))
        for n, (name, c) in enumerate(stops):
            a = -math.pi * 2 / 3 + n * math.pi / 3
            x, y = round_at(a)
            ago = (head - a) % (2 * math.pi)
            lit = max(smooth(1 - ago / 1.0), smooth((ago - 2 * math.pi + 0.16) / 0.16))
            self._card(p, x - 56, y - 18, 112, 36, c, name, None, 0.35 + 0.65 * lit, 0.06 + 0.4 * lit)
        self._text(p, 360, 122, "1/30", 34, WHITE)
        self._text(p, 360, 150, {"ru": "секунды"}.get(self.lang, "of a second"), 13, QColor(150, 162, 192), 200, False)

    def _p_texture(self, p, lt, pct, behind):
        if not behind:
            return
        self._card(p, 42, 60, 232, 144, BLUE, None, None, 0.5)
        self._card(p, 446, 60, 232, 144, GREEN, None, None, 0.5)
        self._text(p, 158, 42, "PS2", 16, BLUE)
        self._text(p, 562, 42, "PSP", 16, GREEN)
        p.setPen(Qt.NoPen)
        for k in range(5):
            p.setBrush(mixc(DIM, CYAN, 0.5 + 0.5 * math.sin(self.t * 5 - k * 0.9)))
            p.drawRoundedRect(QRectF(322 + k * 17, 172, 9, 9), 2, 2)

    def _p_far(self, p, lt, pct, behind):
        w, grey = self.words("w"), QColor(150, 162, 192)
        if behind:
            p.setPen(self._pen(DIM, 2))
            p.drawLine(QPointF(30, 171), QPointF(690, 171))
            return
        for x, size in ((600, 170), (640, 110)):
            fog = QRadialGradient(x, 150, size)
            fog.setColorAt(0, QColor(150, 165, 200, 70))
            fog.setColorAt(1, QColor(150, 165, 200, 0))
            p.fillRect(QRectF(x - size, 0, 2 * size, 171), fog)
        self._text(p, 612, 198, w["fog"], 13, grey, 80)
        beat = self.t * 1.6                 # people: the near ones think at every beat, the far ones at every second
        for x, every in ((86, 1), (196, 1), (232, 1), (366, 2), (400, 2), (524, 2)):
            f = (beat / every) % 1.0
            on = smooth(1 - f * every / 0.7) if f * every < 0.7 else 0.0
            c = mixc(DIM, ORANGE if every == 1 else YELLOW, 0.3 + 0.7 * on)
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawEllipse(QPointF(x, 147), 4.5, 4.5)
            p.drawRoundedRect(QRectF(x - 4.5, 153, 9, 17), 3, 3)
            if on > 0:
                p.setPen(self._pen(QColor(c.red(), c.green(), c.blue(), int(200 * on)), 1.6))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(x, 147), 8 + 5 * (1 - on), 8 + 5 * (1 - on))
        self._text(p, 160, 198, w["each"], 13, ORANGE)
        self._text(p, 445, 198, w["second"], 13, YELLOW)

    def _p_controls(self, p, lt, pct, behind):
        w = self.words("w")
        n = combo_now(lt)
        if behind:
            for k, (name, with_, c, _at) in enumerate(COMBOS):
                y, on = 58 + k * 38, 1.0 if k == n else 0.0
                name, with_ = w.get(name, name), w.get(with_, with_)
                self._card(p, 34, y - 15, 92, 30, c, name, None, 0.3 + 0.7 * on, 0.05 + 0.2 * on)
                self._text(p, 140, y, "SELECT + " + with_, 14, mixc(QColor(118, 130, 164), WHITE, on), 150, on > 0, False, True)
            return
        c, (x, y) = COMBOS[n][2], COMBOS[n][3]
        for bx, name, hit in ((370, "L", n == 0), (630, "R", n == 1)):
            self._card(p, bx - 24, 50, 48, 20, c if hit else BLUE, name, None, 1.0 if hit else 0.4, 0.3 if hit else 0.05)
        self._card(p, SELECT[0] - 36, SELECT[1] - 10, 72, 20, c, None, None, 1.0, 0.3)
        self._text(p, SELECT[0], SELECT[1], "SELECT", 12, WHITE, 66)
        if n >= 2:
            q = 5 + 3 * (0.5 + 0.5 * math.sin(self.t * 7))
            p.setPen(self._pen(c, 2.4))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(x, y), (20 if n == 4 else 7) + q, (20 if n == 4 else 7) + q)

    def _p_yours(self, p, lt, pct, behind):
        w = self.words("w")
        if behind:
            self._card(p, 60, 34, 236, 80, BLUE, None, None, 1.0, 0.1)
            self._text(p, 178, 52, "PS2RC", 18, WHITE)
            self._text(p, 178, 75, w["rules"], 13, QColor(170, 182, 212), 220, False)
            self._text(p, 178, 95, w["own"], 13, QColor(170, 182, 212), 220, False)
            return
        self._text(p, 86, 178, w["yourdisc"], 14, ORANGE, 84)
        self._text(p, 606, 214, w["game"], 15, GREEN)

    def _p_ark(self, p, lt, pct, behind):
        w, on = self.words("w"), ark_on(lt)
        if behind:
            for n, (name, c, a, b) in enumerate(ARK_ROWS):
                y = 62 + n * 46
                self._text(p, 340, y, name, 13, mixc(c, WHITE, 0.4), 104)
                self._card(p, 394, y - 12, 158 + 170 * (b / a - 1) * on, 24, c, None, None, 0.5 + 0.5 * on, 0.05 + 0.1 * on)
                v = mix(a, b, on)
                text = "%d %s" % (round(v), w["mhz"]) if a > 100 else "\u00d7%.2f" % v if a == 1 else "%.1f MiB/s" % v
                self._text(p, 562 + 170 * (b / a - 1) * on, y, text, 14, mixc(QColor(150, 162, 192), WHITE, on), 84, left=True)
            self._card(p, 44, 84, 210, 132, BLUE, None, None, 0.5 + 0.5 * on)
            self._text(p, 149, 200, "PSP", 17, mixc(BLUE, WHITE, 0.3))
            p.setPen(self._pen(mixc(DIM, CYAN, on), 2))
            p.setBrush(QColor(12, 16, 28))
            p.drawRoundedRect(QRectF(89, 102, 120, 72), 5, 5)               # the slot
            if on > 0:
                for k in range(4):                                          # the power reaches every part
                    y = 62 + k * 46
                    q = QColor(ARK_ROWS[k][1])
                    q.setAlpha(int(150 * on * (0.6 + 0.4 * math.sin(self.t * 6 - k))))
                    p.setPen(self._pen(q, 2))
                    p.setBrush(Qt.NoBrush)
                    path = QPainterPath(QPointF(256, 150))
                    path.cubicTo(286, 150, 262, y, 288, y)
                    p.drawPath(path)
            return
        y = mix(-6, 108, smooth((lt - 1.2) / (ARK_IN - 1.2)))
        p.setPen(Qt.NoPen)
        p.setBrush(YELLOW)
        for k in range(8):
            p.drawRoundedRect(QRectF(104 + k * 11.6, y + 52, 6, 11), 1, 1)
        self._card(p, 95, y, 108, 54, CYAN, "ARK", w["asked"], 1.0, 0.16 + 0.2 * on * (0.5 + 0.5 * math.sin(self.t * 6)))

    def _p_arkmem(self, p, lt, pct, behind):
        w = self.words("w")
        n = 24 + sum(lt > 2.7 + k * 0.09 for k in range(27))
        if behind:
            self._card(p, 128, 66, 464, 104, mixc(BLUE, CYAN, (n - 24) / 27), None, None, 0.7)
            return
        self._text(p, 360, 40, "%d %s" % (n, w["mb"]), 27, mixc(BLUE, CYAN, (n - 24) / 27) if n > 24 else WHITE)
        on = span(lt, 1.4, 1.9)
        self._text(p, 336, 202, "ARK: Use Extra Memory", 15, mixc(QColor(118, 130, 164), WHITE, on), 240)
        p.setPen(self._pen(mixc(DIM, GREEN, on), 2))                        # a switch
        p.setBrush(mixc(BODY, GREEN, 0.4 * on))
        p.drawRoundedRect(QRectF(452, 192, 40, 20), 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(mixc(DIM, WHITE, on))
        p.drawEllipse(QPointF(462 + 20 * on, 202), 6, 6)

    def _p_faster(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        for row, name in enumerate((w["ps2disc"], w["mstick"])):
            y, c = (70, 178)[row], (ORANGE, GREEN)[row]
            full = span(lt, 1.8 + LOAD_S[row], 2.2 + LOAD_S[row])
            self._card(p, 390, y - 26, 268, 52, c, None, None, 0.55 + 0.45 * full, 0.03 + 0.12 * full)
            self._text(p, 172, y - 36, name, 15, mixc(c, WHITE, 0.35), 200, left=True)
            if row and full > 0:
                o = p.opacity()
                p.setOpacity(o * full)
                self._text(p, 524, y - 40, w["times"], 17, GREEN, 260)
                p.setOpacity(o)

    def _p_minus(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        self._text(p, 360, 22, w["persec"], 14, QColor(150, 162, 192), 400)
        for row, name in enumerate((w["limit"], w["oced"])):
            y, c = (84, 176)[row], (GREEN, ORANGE)[row]
            self._card(p, 60, y - 17, 504, 34, c, None, None, 0.7, 0.04)
            self._text(p, 62, y - 34, name, 16, mixc(c, WHITE, 0.35), 260, left=True)
            n = int(clamp((lt - 1.2) / 4.0) * FPS[row] + 0.001)
            self._text(p, 634, y, w["about"] % n if row and lt > 5.4 else str(n), 20, c, 124)

    def _p_detour(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        for c, pts, y, name in ((GREEN, [(150, 64), (590, 64)], 64, w["native"]), (ORANGE, WAY, 170, "PS2RC")):
            p.setPen(self._pen(mixc(DIM, c, 0.35), 2.4))
            p.setBrush(Qt.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(*q) for q in pts]))
            self._text(p, 360, y - (24 if c is GREEN else 58), name, 16, mixc(c, WHITE, 0.35), 300)
            self._card(p, 44, y - 21, 96, 42, c, "PS2" if c is ORANGE else "PSP", None, 0.8)
            self._card(p, 602, y - 21, 76, 42, c, None, None, 0.8, 0.12)
            p.setPen(self._pen(c, 3.4))
            p.drawPolyline(QPolygonF([QPointF(630, y), QPointF(637, y + 8), QPointF(652, y - 8)]))

    def _p_trade(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        self._text(p, 452, 36, w["native"], 15, mixc(GREEN, WHITE, 0.3), 150)
        self._text(p, 610, 36, "PS2RC", 15, mixc(ORANGE, WHITE, 0.3), 150)
        for row, name in enumerate(w["trade"].split("; ")):
            y, on = 74 + row * 40, span(lt, 0.8 + row * 1.5, 1.4 + row * 1.5)
            self._text(p, 44, y, name, 15, mixc(QColor(96, 106, 138), WHITE, on), 330, left=True)
            for x, c, wins in ((452, GREEN, row < 2), (610, ORANGE, row > 1)):
                self._card(p, x - 62, y - 15, 124, 30, c if wins else DIM, None, None, 0.35 + 0.65 * on * wins, 0.02 + 0.1 * on * wins)

    def _p_buffers(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        for n, (key, c) in enumerate((("bdraw", ORANGE), ("bready", CYAN), ("bshow", GREEN))):
            x = 132 + n * 228
            self._card(p, x - 74, 68, 148, 120, c, None, None, 0.7, 0.03)
            self._text(p, x, 48, w[key], 15, mixc(c, WHITE, 0.25))
            if n < 2:
                p.setPen(self._pen(DIM, 2.4))
                p.drawPolyline(QPolygonF([QPointF(x + 108, 120), QPointF(x + 118, 128), QPointF(x + 108, 136)]))

    def _p_reader(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        run = self.t * 34
        for n, (key, c, base) in enumerate((("inside", ORANGE, 112), ("apart", GREEN, 218))):
            self._text(p, 262, base - 78, w[key], 13, mixc(c, WHITE, 0.3), 300, left=True)
            p.setPen(self._pen(DIM, 1.6))
            p.drawLine(QPointF(262, base + 1), QPointF(600, base + 1))
            p.save()
            p.setClipRect(QRectF(262, base - 70, 338, 71))
            for k in range(17):
                x = (k * 22 - run) % 374 + 240
                slow = n == 0 and k % 6 == 2                                # 1 pixel = 1 millisecond
                h = 51 if slow else 27 + 3 * RND[k][n]
                p.setPen(Qt.NoPen)
                p.setBrush(RED if slow else mixc(DIM, c, 0.75))
                p.drawRoundedRect(QRectF(x, base - h, 15, h), 2, 2)
            p.restore()
            self._text(p, 612, base - (44 if n == 0 else 24), ("51 " if n == 0 else "30 ") + w["ms"], 20, RED if n == 0 else GREEN, 80, left=True)

    def _p_eboot(self, p, lt, pct, behind):
        if not behind:
            return
        w = self.words("w")
        grey = QColor(150, 162, 192)
        for n, (name, what, c) in enumerate(PARTS):
            y = 36 + n * 38
            self._card(p, 34, y, 170, 32, c, None, None, 0.8, 0.1)
            self._text(p, 44, y + 10, name, 13, mixc(c, WHITE, 0.45), 150, True, True, True)
            self._text(p, 44, y + 22, w[what], 11, grey, 150, False, False, True)
        self._card(p, 316, 32, 126, 192, GREEN)
        self._text(p, 379, 210, "EBOOT.PBP", 16, WHITE, 116)
        for n, (_name, _what, c) in enumerate(PARTS):                       # the layers of the file
            lit = 0.35 + 0.65 * smooth(0.5 + 0.5 * math.sin(self.t * 2.3 - n * 0.9))
            p.setPen(Qt.NoPen)
            p.setBrush(mixc(BODY, c, lit))
            p.drawRoundedRect(QRectF(326, 54 + n * 31 - (2 if n == 4 else 0), 106, 24), 4, 4)
        self._card(p, 524, 32, 162, 192, ORANGE)
        self._text(p, 605, 48, "Memory Stick", 14, ORANGE, 150)
        self._text(p, 536, 76, "PSP / GAME", 13, grey, 140, True, True, True)
        p.setPen(self._pen(DIM, 1.8))
        p.drawLine(QPointF(545, 88), QPointF(545, 186))
        for n, (text, c) in enumerate((("EBOOT.PBP", GREEN), (w["data"], BLUE), (w["conf"], YELLOW))):
            y = 106 + n * 40
            p.setPen(self._pen(DIM, 1.8))
            p.drawLine(QPointF(545, y), QPointF(556, y))
            self._card(p, 558, y - 14, 118, 28, c, None, None, 0.8, 0.12)
            self._text(p, 617, y, text, 13, WHITE, 108, n == 0)

    def _p_memory(self, p, lt, pct, behind):
        w = self.words("w")
        if behind:
            self._card(p, 62, 56, 128, 156, BLUE)
            self._text(p, 126, 36, "PS2: 32 " + w["mb"], 17, BLUE)
            self._card(p, 420, 56, 260, 156, GREEN)
            self._text(p, 550, 36, "PSP: 64 " + w["mb"], 17, GREEN)
            p.setPen(self._pen(mixc(DIM, CYAN, 0.6), 1.6))
            p.setBrush(QColor(20, 27, 44))
            p.drawRoundedRect(QRectF(432, 60, 122, 148), 5, 5)
            for y, h, c, text, size in ((60, 58, ORANGE, w["code"], "13 " + w["mb"]), (124, 84, YELLOW, w["buf"], "")):
                self._card(p, 564, y, 106, h, c, None, None, 0.7, 0.12)
                words = text.split(", ")
                n = len(words) + bool(size)
                for k, one in enumerate(words + ([size] if size else [])):
                    self._text(p, 617, y + h / 2 + (k - (n - 1) / 2) * 17, one, 13, WHITE if one != size else c, 98, one == size)
            return
        self._text(p, 493, 222, w["ram"] + ": 28 " + w["mb"], 12, CYAN, 180)

    def _p_disc(self, p, lt, pct, behind):
        k = span(lt, 2.3, 2.9)
        if behind or k <= 0:
            return
        x, y, r, _f = disc_pose(lt)         # the reading beam
        ex, ey = x + 98 * math.cos(1.0), y + 98 * math.sin(1.0)
        p.setOpacity(p.opacity() * k)
        p.setPen(self._pen(QColor(245, 200, 75, 150), 3))
        p.drawLine(QPointF(ex, ey), QPointF(x + 27 * math.cos(1.0), y + 27 * math.sin(1.0)))
        p.setPen(self._pen(YELLOW))
        p.setBrush(BODY)
        q = 36 + 20 * (0.5 + 0.5 * math.sin(self.t * 2.2))
        p.save()
        p.translate(x + (q + 12) * math.cos(1.0), y + (q + 12) * math.sin(1.0))
        p.rotate(math.degrees(1.0))
        p.drawRoundedRect(QRectF(-9, -7, 18, 14), 3, 3)
        p.restore()

    def _p_scan(self, p, lt, pct, behind):
        lx, ly = lens(self.t)
        if behind:                          # calls between the functions under the lens
            near = sorted(range(N), key=lambda i: math.hypot(*(a - b for a, b in zip(grid(i, 12, 173, 62, 34, 32), (lx, ly)))))
            for n, i in enumerate(near[:7]):
                x, y = grid(i, 12, 173, 62, 34, 32)
                q = smooth(1 - math.hypot(x - lx, y - ly) / 78)
                for m in (17, 29):
                    x2, y2 = grid((i * 7 + m) % N, 12, 173, 62, 34, 32)
                    c = QColor(CYAN if m == 17 else YELLOW)
                    c.setAlpha(int(170 * q))
                    p.setPen(self._pen(c, 1.6))
                    path = QPainterPath(QPointF(x, y))
                    path.cubicTo(QPointF(x, (y + y2) / 2 - 24), QPointF(x2, (y + y2) / 2 - 24), QPointF(x2, y2))
                    p.drawPath(path)
            return
        p.setPen(self._pen(WHITE, 4.5))
        p.drawLine(QPointF(lx + 28, ly + 28), QPointF(lx + 52, ly + 52))
        p.setPen(self._pen(WHITE, 3))
        p.setBrush(QColor(120, 180, 255, 26))
        p.drawEllipse(QPointF(lx, ly), 39, 39)

    def _gear(self, p, x, y, r, teeth, a, c):
        p.save()
        p.translate(x, y)
        p.rotate(a)
        path = QPainterPath()
        for k in range(teeth * 4):
            q = 2 * math.pi * (k - 0.5) / (teeth * 4)
            rr = r if k % 4 in (0, 1) else r * 0.78
            pt = QPointF(rr * math.cos(q), rr * math.sin(q))
            path.lineTo(pt) if k else path.moveTo(pt)
        path.closeSubpath()
        p.setPen(self._pen(c, 2.4))
        p.setBrush(mixc(BODY, c, 0.22))
        p.drawPath(path)
        p.setBrush(BG0)
        p.drawEllipse(QPointF(0, 0), r * 0.3, r * 0.3)
        p.restore()

    def _p_translate(self, p, lt, pct, behind):
        if behind:
            self._text(p, 96, 46, "EE  (PS2)", 18, ORANGE)
            self._text(p, 624, 46, "{ C }", 19, GREEN)
            return
        p.setPen(self._pen(BLUE, 3))
        p.setBrush(BODY)
        p.drawRoundedRect(QRectF(292, 66, 136, 132), 12, 12)
        p.setPen(Qt.NoPen)
        p.setBrush(BG0)
        for x in (287, 423):                # the slots
            p.drawRoundedRect(QRectF(x, 100, 10, 64), 4, 4)
        a = self.t * 46
        self._text(p, 360, 212, "PS2RC", 14, BLUE)
        self._gear(p, 342, 118, 30, 10, a, YELLOW)
        self._gear(p, 383.5, 151, 23.5, 8, -a * 10 / 8 + 14, CYAN)
        for k in range(5):
            p.setPen(Qt.NoPen)
            p.setBrush(GREEN if int(self.t * 5) % 5 == k else DIM)
            p.drawEllipse(QPointF(340 + k * 10, 80), 2.6, 2.6)

    def _p_modules(self, p, lt, pct, behind):
        if not behind:
            return
        for k, c in enumerate((BLUE, ORANGE, GREEN)):
            x = 200 + k * 160
            p.setPen(self._pen(c))
            p.setBrush(BODY)
            p.drawRoundedRect(QRectF(x - 62, 44, 124, 172), 8, 8)
            p.setPen(self._pen(DIM, 1.6))
            p.drawLine(QPointF(x - 50, 122), QPointF(x + 50, 122))
            if k == 0:                      # sound
                path = QPainterPath()
                for j in range(49):
                    q = j / 48
                    y = 84 + 20 * math.sin(math.pi * q) * math.sin(q * 15 - self.t * 5) * (0.6 + 0.4 * math.sin(self.t * 1.7))
                    path.lineTo(QPointF(x - 44 + 88 * q, y)) if j else path.moveTo(QPointF(x - 44, y))
                p.setPen(self._pen(CYAN))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            elif k == 1:                    # settings
                for j in range(3):
                    y = 66 + j * 18
                    p.setPen(self._pen(DIM, 3))
                    p.drawLine(QPointF(x - 40, y), QPointF(x + 40, y))
                    p.setPen(Qt.NoPen)
                    p.setBrush(YELLOW)
                    p.drawEllipse(QPointF(x + 30 * math.sin(self.t * (0.9 + 0.35 * j) + j * 2), y), 5.5, 5.5)
            else:                           # 3D
                a = self.t * 0.9
                v = [(sx * math.cos(a) - sz * math.sin(a), sy, sx * math.sin(a) + sz * math.cos(a))
                     for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
                q = [QPointF(x + 21 * vx, 84 + 19 * vy + 6 * vz * 0.9) for vx, vy, vz in v]
                p.setPen(self._pen(GREEN, 2))
                for m in range(8):
                    for n in range(m + 1, 8):
                        if bin(m ^ n).count("1") == 1:
                            p.drawLine(q[m], q[n])

    def _p_compile(self, p, lt, pct, behind):
        if not behind:
            return
        for side in (-1, 1):                # tracks with pulses: work in, code out
            for k in range(6):
                y0, y1 = 82 + k * 20, 132 + (k - 2.5) * 34
                x0, x1, xe = 360 + side * 106, 360 + side * (150 + 9 * abs(k - 2.5)), 360 + side * 300
                c = ORANGE if side < 0 else GREEN
                pts = [QPointF(x0, y0), QPointF(x1 - side * 8, y0), QPointF(x1 + side * 14, y1), QPointF(xe, y1)]
                p.setPen(self._pen(DIM, 2))
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(QPolygonF(pts))
                u = (self.t * 0.55 + RND[k + (side + 1) * 5][0]) % 1.0
                q = (1 - u if side < 0 else u) * 3
                s = min(2, int(q))
                pt = pts[s] + (pts[s + 1] - pts[s]) * (q - s)
                p.setPen(Qt.NoPen)
                g = QColor(c)
                g.setAlpha(70)
                p.setBrush(g)
                p.drawEllipse(pt, 7, 7)
                p.setBrush(c)
                p.drawEllipse(pt, 3.4, 3.4)
        p.setPen(Qt.NoPen)
        p.setBrush(YELLOW)
        for k in range(6):
            for x in (258, 450):
                p.drawRoundedRect(QRectF(x, 78 + k * 20, 12, 8), 2, 2)
        p.setPen(self._pen(BLUE, 3))
        p.setBrush(BODY)
        p.drawRoundedRect(QRectF(268, 62, 184, 140), 8, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(DIM)
        p.drawEllipse(QPointF(280, 73), 3, 3)
        self._text(p, 360, 44, "Allegrex", 15, BLUE)

    def _p_pack(self, p, lt, pct, behind):
        if behind:
            p.setBrush(Qt.NoBrush)
            for k in range(3):
                u = (self.t * 0.35 + k / 3) % 1.0
                c = QColor(GREEN)
                c.setAlpha(int(70 * math.sin(math.pi * u)))
                p.setPen(self._pen(c, 2))
                q = 240 * (1 - u) + 40
                p.drawEllipse(QPointF(360, 134), q, q * 0.42)

    def _p_movies(self, p, lt, pct, behind):
        if not behind:
            return
        p.setClipRect(QRectF(-700, 0, 700 + 562, H))
        p.fillRect(QRectF(-700, 84, 1400, 96), BODY)
        p.setPen(self._pen(BLUE))
        p.drawLine(QPointF(-700, 84), QPointF(562, 84))
        p.drawLine(QPointF(-700, 180), QPointF(562, 180))
        p.setPen(Qt.NoPen)
        p.setBrush(DIM)
        s = self.t * 62
        for k in range(-40, 42):
            x = k * 16 + s % 16
            p.drawRoundedRect(QRectF(x, 89, 8, 7), 1.5, 1.5)
            p.drawRoundedRect(QRectF(x, 168, 8, 7), 1.5, 1.5)
        p.setPen(self._pen(DIM, 2))
        for k in range(-7, 7):
            x = k * 112 + s % 112 - 9
            p.drawLine(QPointF(x, 100), QPointF(x, 164))

    def _p_verify(self, p, lt, pct, behind):
        if behind:
            return
        y = scan_y(self.t)
        g = QLinearGradient(0, y - 16, 0, y + 16)
        for q, a in ((0, 0), (0.5, 120), (1, 0)):
            g.setColorAt(q, QColor(90, 210, 140, a))
        p.fillRect(QRectF(262, y - 16, 196, 32), g)
        p.setPen(self._pen(GREEN, 2.6))
        p.drawLine(QPointF(256, y), QPointF(464, y))

    def _p_done(self, p, lt, pct, behind):
        k = back((lt - 2.3) / 0.6) if lt > 2.3 else 0
        if behind or k <= 0:
            return
        p.translate(516, 64)                # the tick
        p.scale(k, k)
        p.setPen(self._pen(BG0, 4))
        p.setBrush(GREEN)
        p.drawEllipse(QPointF(0, 0), 20, 20)
        p.setPen(self._pen(BG0, 5))
        p.drawPolyline(QPolygonF([QPointF(-9, 0), QPointF(-2, 7), QPointF(9, -7)]))

    def _p_error(self, p, lt, pct, behind):
        if behind:
            return
        y = 118 + 3 * math.sin(self.t * 2)
        p.setPen(self._pen(ORANGE, 4))
        p.setBrush(BODY)
        p.drawPolygon(QPolygonF([QPointF(360, y - 52), QPointF(418, y + 46), QPointF(302, y + 46)]))
        p.setPen(self._pen(ORANGE, 8))
        p.drawLine(QPointF(360, y - 18), QPointF(360, y + 10))
        p.drawPoint(QPointF(360, y + 29))


class ConvertStory(QWidget):
    """the screen the film is shown on; no work while nobody looks"""

    def __init__(self, film, parent=None, fps=30):
        super().__init__(parent)
        self.film = film
        film.catch_up()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(300, 80)
        self.last = time.perf_counter()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(int(1000 / fps))
        self.timer.timeout.connect(self._tick)

    def sizeHint(self):
        return QSize(int(W), int(H))

    def showEvent(self, e):
        self.last = time.perf_counter()
        self.timer.start()

    def hideEvent(self, e):
        self.timer.stop()

    def _tick(self):
        now = time.perf_counter()
        self.film.advance(min(0.1, now - self.last))
        self.last = now
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        self.film.render_to(p, self.width(), self.height())
        p.end()
