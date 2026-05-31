import sqlite3
import threading
import time
import os
import json
from flask import Flask, request, jsonify, Response, send_from_directory
import telebot
from telebot import types

app = Flask(__name__)

# =====================================================================
# НАСТРОЙКИ СИСТЕМЫ
# =====================================================================
BOT_TOKEN = '8894628275:AAHMfPCbIIj9JOjuZSHCFOD0e1PHWgs4ejE'
bot = telebot.TeleBot(BOT_TOKEN)

UPLOAD_FOLDER = 'uploads'
if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

SERVER_DOMAIN = "192.168.0.121:8080" 

RATE_LIMIT_STORE = {}
MAX_TOKENS = 30       
REFILL_RATE = 0.5     

reg_cache = {}

# =====================================================================
# ЗАЩИТА ОТ ПЕРЕГРУЗКИ
# =====================================================================
def is_rate_limited(ip_address):
    current_time = time.time()
    if ip_address not in RATE_LIMIT_STORE:
        RATE_LIMIT_STORE[ip_address] = {"tokens": MAX_TOKENS, "last_check": current_time}
        return False

    client_data = RATE_LIMIT_STORE[ip_address]
    elapsed = current_time - client_data["last_check"]
    client_data["tokens"] += elapsed * REFILL_RATE
    if client_data["tokens"] > MAX_TOKENS:
        client_data["tokens"] = MAX_TOKENS
    client_data["last_check"] = current_time

    if client_data["tokens"] >= 1:
        client_data["tokens"] -= 1
        return False
    return True

@app.before_request
def check_rate_limits():
    if request.path.startswith('/uploads/'):
        return
    if is_rate_limited(request.remote_addr):
        return Response(json.dumps({"error": "Enhance Your Calm", "error_code": 420}), status=420, mimetype='application/json')

# =====================================================================
# БАЗА ДАННЫХ
# =====================================================================
def init_db():
    conn = sqlite3.connect('twitter.db')
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            avatar_url TEXT DEFAULT '',
            telegram_id INTEGER
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tweets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            image_url TEXT DEFAULT NULL,
            created_at TEXT NOT NULL
        )
    ''')
    conn.commit()
    conn.close()

# =====================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ И ЭНДПОИНТЫ АУТЕНТИФИКАЦИИ (OAUTH / XAUTH)
# =====================================================================
def get_tweet_object(tid, text, image_url, created_at, uid, username, name, avatar):
    obj = {
        "id": int(tid), "id_str": str(tid), "text": text, "created_at": created_at, "source": "Twitter for Android",
        "user": {
            "id": int(uid), "id_str": str(uid), "name": name, "screen_name": username,
            "profile_image_url": avatar, "profile_image_url_https": avatar
        }
    }
    if image_url:
        obj["entities"] = {"media": [{"id": int(tid), "id_str": str(tid), "media_url": image_url, "url": image_url, "type": "photo"}]}
    return obj

def get_user_id_from_request():
    """Универсальный перехватчик юзера: из Header (OAuth) или из Basic Auth"""
    auth_header = request.headers.get('Authorization', '')
    username = None
    
    # 1. Проверяем OAuth заголовок клиента
    if 'oauth_token' in auth_header:
        for item in auth_header.split(','):
            if 'oauth_token' in item:
                try: username = item.split('=')[1].replace('"', '').strip().split('_')[0]
                except: pass
    
    # 2. Если OAuth нет, проверяем обычную Basic авторизацию
    if not username and request.authorization:
        username = request.authorization.username

    if username:
        conn = sqlite3.connect('twitter.db')
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE username = ? OR email = ?", (username, username.lower()))
        res = cursor.fetchone()
        conn.close()
        if res: return res[0]
        
    return 1 # Дефолтный ID, если не нашли

# --- СТАДИИ АВТОРИЗАЦИИ ДЛЯ СТАРЫХ КЛИЕНТОВ ---
@app.route('/oauth/request_token', methods=['POST', 'GET'])
def oauth_request_token():
    # Отдаем временный токен в формате x-www-form-urlencoded
    return "oauth_token=fake_request_token&oauth_token_secret=fake_secret&oauth_callback_confirmed=true"

@app.route('/oauth/access_token', methods=['POST', 'GET'])
def oauth_access_token():
    # Извлекаем данные, которые ввел юзер в приложении (XAuth передает x_auth_username и x_auth_password)
    combined = {**request.args, **request.form}
    username = combined.get('x_auth_username', 'retro_user')
    password = combined.get('x_auth_password', '')

    conn = sqlite3.connect('twitter.db')
    cursor = conn.cursor()
    cursor.execute("SELECT id, username FROM users WHERE (username = ? OR email = ?) AND password = ?", (username, username.lower(), password))
    user = cursor.fetchone()
    conn.close()

    if user:
        # Генерируем строку токена, зашивая туда юзернейм для последующего распознавания
        return f"oauth_token={user[1]}_fake_access_token&oauth_token_secret=fake_secret_key&user_id={user[0]}&screen_name={user[1]}"
    
    return Response(json.dumps({"errors": [{"code": 32, "message": "Could not authenticate you."}]}), status=401, mimetype='application/json')

# =====================================================================
# ТЕЛЕГРАМ БОТ (ТОЛЬКО РЕГИСТРАЦИЯ)
# =====================================================================
@bot.message_handler(commands=['start'])
def send_welcome(message):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(types.KeyboardButton("📝 Создать аккаунт"))
    bot.reply_to(message, "🕊️ Бот Твиттера активен.", reply_markup=markup)

@bot.message_handler(func=lambda message: message.text == "📝 Создать аккаунт")
def start_registration(message):
    chat_id = message.chat.id
    reg_cache[chat_id] = {}
    msg = bot.reply_to(message, "Шаг 1/4: Введи Email:")
    bot.register_next_step_handler(msg, reg_get_email)

def reg_get_email(message):
    chat_id = message.chat.id
    reg_cache[chat_id]['email'] = message.text.strip().lower()
    msg = bot.reply_to(message, "Шаг 2/4: Пароль:")
    bot.register_next_step_handler(msg, reg_get_password)

def reg_get_password(message):
    chat_id = message.chat.id
    reg_cache[chat_id]['password'] = message.text.strip()
    msg = bot.reply_to(message, "Шаг 3/4: Юзернейм (БЕЗ @):")
    bot.register_next_step_handler(msg, reg_get_username)

def reg_get_username(message):
    chat_id = message.chat.id
    reg_cache[chat_id]['username'] = message.text.strip().replace("@", "").lower()
    msg = bot.reply_to(message, "Шаг 4/4: Твое Имя в Твиттере:")
    bot.register_next_step_handler(msg, reg_finalize)

def reg_finalize(message):
    chat_id = message.chat.id
    name = message.text.strip()
    email = reg_cache[chat_id]['email']
    password = reg_cache[chat_id]['password']
    username = reg_cache[chat_id]['username']
    default_avatar = 'https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png'
    
    try:
        conn = sqlite3.connect('twitter.db')
        cursor = conn.cursor()
        cursor.execute("INSERT INTO users (email, password, username, name, avatar_url, telegram_id) VALUES (?, ?, ?, ?, ?, ?)", 
                       (email, password, username, name, default_avatar, message.from_user.id))
        conn.commit()
        conn.close()
        bot.reply_to(message, f"🎉 Создано!\n📧 Логин: `{username}`\n🔑 Пароль: `{password}`", parse_mode="Markdown")
    except Exception as e:
        bot.reply_to(message, f"❌ Ошибка: {e}")
    if chat_id in reg_cache: del reg_cache[chat_id]

# =====================================================================
# API TWITTER СТАНДАРТНЫЕ ЭНДПОИНТЫ
# =====================================================================
@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/account/verify_credentials.json', methods=['GET', 'POST'])
@app.route('/1/account/verify_credentials.json', methods=['GET', 'POST'])
@app.route('/1.1/account/verify_credentials.json', methods=['GET', 'POST'])
def verify_credentials():
    auth_uid = get_user_id_from_request()
    conn = sqlite3.connect('twitter.db')
    cursor = conn.cursor()
    cursor.execute("SELECT id, username, name, avatar_url FROM users WHERE id = ?", (auth_uid,))
    user = cursor.fetchone()
    conn.close()

    uid, username, name, avatar = user if user else (1, "retro", "Ретро Юзер", "https://abs.twimg.com/sticky/default_profile_images/default_profile_normal.png")
    user_obj = {
        "id": int(uid), "id_str": str(uid), "name": name, "screen_name": username,
        "profile_image_url": avatar, "profile_image_url_https": avatar,
        "followers_count": 500, "friends_count": 100, "statuses_count": 25
    }
    return Response(json.dumps(user_obj, ensure_ascii=False), mimetype='application/json')

@app.route('/statuses/home_timeline.json', methods=['GET'])
@app.route('/1/statuses/home_timeline.json', methods=['GET'])
@app.route('/1.1/statuses/home_timeline.json', methods=['GET'])
def home_timeline():
    conn = sqlite3.connect('twitter.db')
    cursor = conn.cursor()
    cursor.execute('''
        SELECT tweets.id, tweets.text, tweets.image_url, tweets.created_at, users.id, users.username, users.name, users.avatar_url 
        FROM tweets 
        JOIN users ON tweets.user_id = users.id 
        ORDER BY tweets.id DESC LIMIT 40
    ''')
    rows = cursor.fetchall()
    conn.close()
    timeline = [get_tweet_object(*row) for row in rows]
    return Response(json.dumps(timeline, ensure_ascii=False), mimetype='application/json')

@app.route('/statuses/update.json', methods=['POST'])
@app.route('/1/statuses/update.json', methods=['POST'])
@app.route('/1.1/statuses/update.json', methods=['POST'])
def update_status():
    tweet_text = request.form.get('status') or request.args.get('status') or ""
    user_id = get_user_id_from_request()
    image_url = None

    if 'media[]' in request.files or 'media' in request.files:
        file = request.files.get('media[]') or request.files.get('media')
        if file and file.filename != '':
            filename = f"tweet_{int(time.time())}.jpg"
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            image_url = f"http://{SERVER_DOMAIN}/uploads/{filename}"
            if not tweet_text: tweet_text = "Добавил фото"

    formatted_time = time.strftime("%a %b %d %H:%M:%S +0000 %Y")
    conn = sqlite3.connect('twitter.db')
    cursor = conn.cursor()
    cursor.execute("INSERT INTO tweets (user_id, text, image_url, created_at) VALUES (?, ?, ?, ?)", 
                   (user_id, tweet_text, image_url, formatted_time))
    conn.commit()
    
    cursor.execute("SELECT id, text, image_url, created_at FROM tweets WHERE id = last_insert_rowid()")
    tid, text, img, created_at = cursor.fetchone()
    cursor.execute("SELECT id, username, name, avatar_url FROM users WHERE id = ?", (user_id,))
    uid, username, name, avatar = cursor.fetchone()
    conn.close()

    response_obj = get_tweet_object(tid, text, img, created_at, uid, username, name, avatar)
    return Response(json.dumps(response_obj, ensure_ascii=False), mimetype='application/json')

@app.route('/account/rate_limit_status.json', methods=['GET'])
@app.route('/1/account/rate_limit_status.json', methods=['GET'])
def rate_limit():
    return jsonify({"remaining_hits": 150, "hourly_limit": 150})

if __name__ == '__main__':
    init_db()
    threading.Thread(target=lambda: bot.infinity_polling(), daemon=True).start()
    app.run(host='0.0.0.0', port=8080)