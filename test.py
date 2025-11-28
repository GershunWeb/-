import os
import logging
import asyncio
from typing import List, Dict, Any
import aiosqlite
from aiogram import Bot, Dispatcher, executor, types
from aiogram.utils.callback_data import CallbackData
from aiogram.utils.markdown import escape_md

# ---------- CONFIG ----------
TOKEN = "8458853116:AAHXfgZiByRr28AZ2ahf0pTtdlX2ibD6NrA"
ADMIN_ID = 2035155432
DB_PATH = 'bot_data.db'
PAGE_SIZE = 4

logging.basicConfig(level=logging.INFO)
bot = Bot(token=TOKEN)
dp = Dispatcher(bot)

# callback factories
cb_product = CallbackData('product', 'action', 'id')  # product:view:12, product:add:12
cb_page = CallbackData('page', 'num')
cb_cart = CallbackData('cart', 'action', 'id')  # cart:remove:12

# ---------- HELPERS: DB ----------
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS products(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT,
                price INTEGER NOT NULL,
                currency TEXT DEFAULT '₽',
                photo_url TEXT
            );
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS orders(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                items TEXT,
                total INTEGER,
                status TEXT DEFAULT 'new'
            );
        ''')
        await db.commit()

async def add_sample_products():
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute('SELECT COUNT(1) FROM products')
        count = (await cur.fetchone())[0]
        if count == 0:
            sample = [
                ("Стильный рюкзак", "Водонепроницаемый городской рюкзак 20L", 4990, 'https://i.imgur.com/4QfKuz1.jpg'),
                ("Кожаный ремень", "Ручная работа — премиум", 2590, 'https://i.imgur.com/5QFq6hW.jpg'),
                ("Кроссовки X", "Удобно и модно", 8990, 'https://i.imgur.com/3GvwNBf.jpg'),
                ("Футболка Minimal", "Хлопок 100% — мягкая", 1290, 'https://i.imgur.com/2x33dQF.jpg'),
                ("Наушники HIFI", "Шумоподавление, 30ч работы", 12990, 'https://i.imgur.com/1bX5QH6.jpg'),
                ("Кружка-термос", "Держит тепло 12 часов", 990, 'https://i.imgur.com/8z7W9cQ.jpg')
            ]
            for t, d, p, url in sample:
                await db.execute('INSERT INTO products(title, description, price, photo_url) VALUES (?,?,?,?)', (t,d,p,url))
            await db.commit()

async def fetch_products(offset=0, limit=PAGE_SIZE, query: str=None):
    async with aiosqlite.connect(DB_PATH) as db:
        if query:
            q = f"%{query}%"
            cur = await db.execute('SELECT id, title, description, price, currency, photo_url FROM products WHERE title LIKE ? OR description LIKE ? LIMIT ? OFFSET ?', (q,q,limit,offset))
        else:
            cur = await db.execute('SELECT id, title, description, price, currency, photo_url FROM products LIMIT ? OFFSET ?', (limit,offset))
        rows = await cur.fetchall()
        return rows

async def count_products(query: str=None):
    async with aiosqlite.connect(DB_PATH) as db:
        if query:
            q = f"%{query}%"
            cur = await db.execute('SELECT COUNT(1) FROM products WHERE title LIKE ? OR description LIKE ?', (q,q))
        else:
            cur = await db.execute('SELECT COUNT(1) FROM products')
        return (await cur.fetchone())[0]

async def get_product(pid: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute('SELECT id, title, description, price, currency, photo_url FROM products WHERE id=?', (pid,))
        return await cur.fetchone()

# ---------- HELPERS: UI ----------

def make_product_keyboard(pid: int) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton('🛒 В корзину', callback_data=cb_product.new(action='add', id=str(pid))),
        types.InlineKeyboardButton('🔍 Детали', callback_data=cb_product.new(action='view', id=str(pid)))
    )
    kb.add(types.InlineKeyboardButton('🏠 В каталог', callback_data=cb_page.new(num='1')))
    return kb

async def make_catalog_keyboard(page: int, total_pages: int, query: str=None) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=3)
    # Buttons: prev, page indicator, next
    if page > 1:
        kb.insert(types.InlineKeyboardButton('⬅️', callback_data=cb_page.new(num=str(page-1))))
    kb.insert(types.InlineKeyboardButton(f'Стр {page}/{total_pages}', callback_data='noop'))
    if page < total_pages:
        kb.insert(types.InlineKeyboardButton('➡️', callback_data=cb_page.new(num=str(page+1))))
    # Quick actions
    kb.add(types.InlineKeyboardButton('🔎 Поиск', switch_inline_query_current_chat=''))
    kb.add(types.InlineKeyboardButton('🧺 Корзина', callback_data='cart:open'))
    return kb

# Simple in-memory cart (for demo). For production persist carts in DB per user.
CARTS: Dict[int, Dict[int,int]] = {}  # user_id -> {product_id:qty}

def add_to_cart(user_id: int, product_id: int, qty=1):
    if user_id not in CARTS:
        CARTS[user_id] = {}
    CARTS[user_id][product_id] = CARTS[user_id].get(product_id, 0) + qty

def remove_from_cart(user_id: int, product_id: int):
    if user_id in CARTS and product_id in CARTS[user_id]:
        del CARTS[user_id][product_id]

async def render_cart(user_id: int) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=1)
    items = CARTS.get(user_id, {})
    if not items:
        kb.add(types.InlineKeyboardButton('🛒 Корзина пуста', callback_data='noop'))
        return kb
    total = 0
    for pid, qty in items.items():
        prod = await get_product(pid)
        if prod:
            price = prod[3]
            total += price * qty
            kb.add(types.InlineKeyboardButton(f'{prod[1]} x{qty} — {price}₽', callback_data=cb_cart.new(action='remove', id=str(pid))))
    kb.add(types.InlineKeyboardButton(f'💳 Оформить заказ — {total}₽', callback_data='checkout'))
    kb.add(types.InlineKeyboardButton('◀️ Продолжить покупки', callback_data=cb_page.new(num='1')))
    return kb

# ---------- HANDLERS ----------

@dp.message_handler(commands=['start', 'help'])
async def cmd_start(message: types.Message):
    text = (
        'Привет! 👋 Это современный мультифункциональный бот — каталог, корзина, быстрый поиск и админ-панель. Используй /catalog чтобы открыть товары.'
    )
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add(types.KeyboardButton('🛍 Открыть каталог', request_contact=False))
    kb.add(types.KeyboardButton('🧺 Моя корзина'))
    await message.answer(text, reply_markup=kb)

@dp.message_handler(lambda msg: msg.text == '🛍 Открыть каталог')
async def kb_open_catalog(message: types.Message):
    await send_catalog(message.chat.id, page=1)

@dp.message_handler(lambda msg: msg.text == '🧺 Моя корзина')
async def kb_open_cart(message: types.Message):
    kb = await render_cart(message.from_user.id)
    await message.answer('Твоя корзина:', reply_markup=kb)

@dp.message_handler(commands=['catalog'])
async def cmd_catalog(message: types.Message):
    await send_catalog(message.chat.id, page=1)

async def send_catalog(chat_id: int, page: int = 1, query: str = None):
    total = await count_products(query)
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(page, total_pages))
    offset = (page - 1) * PAGE_SIZE
    rows = await fetch_products(offset=offset, limit=PAGE_SIZE, query=query)

    if not rows:
        await bot.send_message(chat_id, 'Ничего не найдено.')
        return

    for row in rows:
        pid, title, desc, price, currency, photo = row
        # Экранируем спецсимволы для MarkdownV2
        text = f"*{escape_md(title)}*\n{escape_md(desc)}\n\nЦена: *{price}{currency}*"
        kb = make_product_keyboard(pid)

        if photo:
            try:
                await bot.send_photo(
                    chat_id,
                    photo=photo,
                    caption=text,
                    parse_mode='MarkdownV2',
                    reply_markup=kb
                )
            except Exception as e:
                logging.error(f"Ошибка при отправке фото: {e}")
                # fallback — отправка без фото
                await bot.send_message(
                    chat_id,
                    text,
                    parse_mode='MarkdownV2',
                    reply_markup=kb
                )
        else:
            await bot.send_message(
                chat_id,
                text,
                parse_mode='MarkdownV2',
                reply_markup=kb
            )

    # Пагинация
    pag = await make_catalog_keyboard(page, total_pages, query)
    if pag:
        await bot.send_message(chat_id, 'Навигация:', reply_markup=pag)

# Inline query handler for quick search
@dp.inline_handler()
async def inline_search(inline_query: types.InlineQuery):
    q = inline_query.query.strip()
    rows = await fetch_products(offset=0, limit=10, query=q or None)
    results = []
    for r in rows:
        pid, title, desc, price, currency, photo = r
        caption = f'{title}\n{desc}\nЦена: {price}{currency}'
        input_msg = types.InputTextMessageContent(caption)
        # create result with thumb
        res = types.InlineQueryResultArticle(id=str(pid), title=title, input_message_content=input_msg, description=f'{price}{currency} — {desc[:50]}')
        results.append(res)
    await bot.answer_inline_query(inline_query.id, results[:50], cache_time=1)

# Callbacks for product actions
@dp.callback_query_handler(cb_product.filter())
async def on_product_cb(query: types.CallbackQuery, callback_data: dict):
    action = callback_data['action']
    pid = int(callback_data['id'])
    if action == 'view':
        prod = await get_product(pid)
        if not prod:
            await query.answer('Товар не найден', show_alert=True)
            return
        text = f'*{prod[1]}*\n{prod[2]}\n\nЦена: *{prod[3]}{prod[4]}*'
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton('🛒 В корзину', callback_data=cb_product.new(action='add', id=str(pid))))
        kb.add(types.InlineKeyboardButton('◀️ Назад в каталог', callback_data=cb_page.new(num='1')))
        if prod[5]:
            await bot.send_photo(query.message.chat.id, prod[5], caption=text, parse_mode='Markdown', reply_markup=kb)
        else:
            await bot.send_message(query.message.chat.id, text, parse_mode='Markdown', reply_markup=kb)
        await query.answer()
    elif action == 'add':
        add_to_cart(query.from_user.id, pid, qty=1)
        await query.answer('Добавлено в корзину ✅')

@dp.callback_query_handler(cb_page.filter())
async def on_page_cb(query: types.CallbackQuery, callback_data: dict):
    page = int(callback_data['num'])
    await bot.delete_message(query.message.chat.id, query.message.message_id)
    await send_catalog(query.message.chat.id, page=page)

@dp.callback_query_handler(lambda c: c.data and c.data.startswith('cart:'))
async def on_cart_open(query: types.CallbackQuery):
    if query.data == 'cart:open':
        kb = await render_cart(query.from_user.id)
        await query.message.answer('Твоя корзина:', reply_markup=kb)
        await query.answer()

@dp.callback_query_handler(cb_cart.filter())
async def on_cart_cb(query: types.CallbackQuery, callback_data: dict):
    action = callback_data['action']
    pid = int(callback_data['id'])
    if action == 'remove':
        remove_from_cart(query.from_user.id, pid)
        await query.answer('Удалено из корзины')
        # update message
        kb = await render_cart(query.from_user.id)
        try:
            await query.message.edit_reply_markup(reply_markup=kb)
        except Exception:
            pass

@dp.callback_query_handler(lambda c: c.data == 'checkout')
async def on_checkout(query: types.CallbackQuery):
    user_id = query.from_user.id
    items = CARTS.get(user_id, {})
    if not items:
        await query.answer('Корзина пуста', show_alert=True)
        return
    # create order in DB
    total = 0
    parts = []
    for pid, qty in items.items():
        prod = await get_product(pid)
        if prod:
            total += prod[3] * qty
            parts.append(f'{prod[1]} x{qty}')
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT INTO orders(user_id, items, total) VALUES (?,?,?)', (user_id, ', '.join(parts), total))
        await db.commit()
    CARTS[user_id] = {}
    await query.answer('Заказ оформлен! Спасибо ❤️')
    await bot.send_message(user_id, f'Твой заказ на {total}₽ получен. Мы свяжемся с тобой.')

# Admin: add product quickly via command
@dp.message_handler(commands=['addproduct'])
async def cmd_addproduct(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer('Доступ запрещён')
        return
    parts = message.get_args().split('|')
    # Format: title|description|price|photo_url
    if len(parts) < 3:
        await message.answer('Используй: /addproduct Название | Описание | Цена | [photo_url]')
        return
    title = parts[0].strip()
    description = parts[1].strip()
    price = int(parts[2].strip())
    photo = parts[3].strip() if len(parts) > 3 else None
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute('INSERT INTO products(title, description, price, photo_url) VALUES (?,?,?,?)', (title,description,price,photo))
        await db.commit()
    await message.answer('Товар добавлен ✅')

# Fallback: text messages treated as search
@dp.message_handler()
async def fallback_search(message: types.Message):
    q = message.text.strip()
    await send_catalog(message.chat.id, page=1, query=q)

# ---------- STARTUP ----------
async def on_startup(dp):
    await init_db()
    await add_sample_products()
    logging.info('Bot started and DB ready')

if __name__ == '__main__':
    executor.start_polling(dp, on_startup=on_startup)
