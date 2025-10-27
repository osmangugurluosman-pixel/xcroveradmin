from flask import Flask, render_template, request, redirect, url_for, session, jsonify, flash
from functools import wraps
import os
import sys
import logging
from datetime import datetime, timedelta
from dotenv import load_dotenv
from database import Database
from helpers import *
import secrets

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stdout
)
logger = logging.getLogger(__name__)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', secrets.token_hex(32))
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=24)
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024  # 500 MB max upload size

# Log startup info
logger.info("=" * 60)
logger.info("Xcrover Admin Panel Starting...")
logger.info(f"Python version: {sys.version}")
logger.info(f"SECRET_KEY set: {'Yes' if os.getenv('SECRET_KEY') else 'No (using random)'}")
logger.info(f"MONGODB_URI set: {'Yes' if os.getenv('MONGODB_URI') else 'No'}")
logger.info(f"USE_MONGODB_DRIVER: {os.getenv('USE_MONGODB_DRIVER', 'Not set')}")
logger.info("=" * 60)

def get_db():
    if not hasattr(get_db, 'instance'):
        try:
            logger.info("Initializing Database connection...")
            get_db.instance = Database()
            logger.info("Database connection successful!")
        except Exception as e:
            logger.error(f"Database connection failed: {str(e)}")
            raise
    return get_db.instance

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/')
def index():
    return redirect(url_for('dashboard') if session.get('admin_logged_in') else url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        if username == 'admin' and password == 'admin123':
            session['admin_logged_in'] = True
            session['admin_username'] = username
            session.permanent = True
            flash('Giris basarili!', 'success')
            return redirect(url_for('dashboard'))
        flash('Hatali kullanici adi veya sifre!', 'error')
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Cikis yapildi.', 'info')
    return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    db = get_db()
    stats = {
        'total_licenses': db.count('licenses'),
        'active_licenses': db.count('licenses', {'isActive': True}),
        'expired_licenses': 0,  # TODO: Calculate expired
        'total_games': db.count('premium_games') + db.count('denuvo_games'),
        'premium_games': db.count('premium_games'),
        'denuvo_games': db.count('denuvo_games'),
        'open_tickets': db.count('support_tickets', {'status': 'open'}),
        'closed_tickets': db.count('support_tickets', {'status': 'closed'}),
        'total_resellers': db.count('resellers')
    }
    recent_licenses = db.find('licenses', {}, {'sort': {'createdAt': -1}, 'limit': 5})
    recent_tickets = db.find('support_tickets', {}, {'sort': {'createdAt': -1}, 'limit': 5})
    return render_template('dashboard.html', 
                         admin_username=session.get('admin_username'),
                         stats=stats,
                         recent_licenses=recent_licenses,
                         recent_tickets=recent_tickets)

# ==================== LICENSES ====================
@app.route('/licenses')
@login_required
def licenses():
    db = get_db()
    licenses_list = db.find('licenses', {}, {'sort': {'createdAt': -1}})
    return render_template('licenses.html', 
                         admin_username=session.get('admin_username'),
                         licenses=licenses_list)

@app.route('/licenses/add', methods=['POST'])
@login_required
def add_license():
    db = get_db()
    try:
        key = request.form.get('licenseKey', '').strip().upper()
        if not key:
            key = generate_license_key()  # 24 karakter
        
        # Check if exists
        existing = db.find_one('licenses', {'$or': [{'licenseKey': key}, {'key': key}]})
        if existing:
            return jsonify({'success': False, 'message': 'Bu lisans zaten mevcut'}), 400
        
        username = request.form.get('username', '').strip()
        license_type = request.form.get('type', 'basic').strip()
        expires_days = request.form.get('expiresDays', '')
        
        expires_at = None
        if expires_days and expires_days.isdigit() and int(expires_days) > 0:
            expires_at = datetime.utcnow() + timedelta(days=int(expires_days))
        
        license_data = {
            'licenseKey': key,
            'key': key,
            'username': username or None,
            'type': license_type,
            'isActive': True,
            'usageCount': 0,
            'maxUsage': -1,
            'createdAt': datetime.utcnow(),
            'createdBy': session.get('admin_username', 'admin'),
            'lastModifiedAt': datetime.utcnow(),
            'lastModifiedBy': session.get('admin_username', 'admin'),
            'expiresAt': expires_at,
            'notes': request.form.get('notes', '').strip() or None,
            'hwid': None,
            'lastUsed': None,
            'hasDenuvoAccess': license_type == 'premium'
        }
        
        db.insert('licenses', license_data)
        return jsonify({'success': True, 'message': 'Lisans basariyla eklendi', 'licenseKey': key})
    except Exception as e:
        print(f"License add error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/edit/<license_key>', methods=['POST'])
@login_required
def edit_license(license_key):
    db = get_db()
    try:
        max_usage = request.form.get('maxUsage', '-1')
        expires_days = request.form.get('expiresDays', '')
        
        expires_at = None
        if expires_days and expires_days.isdigit():
            expires_at = datetime.utcnow() + timedelta(days=int(expires_days))
        
        update_data = {
            'maxUsage': int(max_usage) if max_usage.lstrip('-').isdigit() else -1,
            'resellerId': request.form.get('resellerId', '').strip() or None,
            'expiresAt': expires_at,
            'notes': request.form.get('notes', '').strip(),
            'lastModifiedAt': datetime.utcnow(),
            'lastModifiedBy': session.get('admin_username')
        }
        
        updated = db.update('licenses', {'licenseKey': license_key}, update_data)
        if not updated:
            updated = db.update('licenses', {'key': license_key}, update_data)
        
        if updated:
            return jsonify({'success': True, 'message': 'Lisans guncellendi'})
        return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/toggle/<license_key>', methods=['POST'])
@login_required
def toggle_license(license_key):
    db = get_db()
    try:
        license_doc = db.find_one('licenses', {'licenseKey': license_key})
        if not license_doc:
            license_doc = db.find_one('licenses', {'key': license_key})
        
        if not license_doc:
            return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
        
        current = boolval_safe(doc_get(license_doc, 'isActive', True))
        new_status = not current
        
        update_data = {
            'isActive': new_status,
            'lastModifiedAt': datetime.utcnow(),
            'lastModifiedBy': session.get('admin_username')
        }
        
        db.update('licenses', {'licenseKey': license_key}, update_data)
        return jsonify({'success': True, 'newStatus': new_status})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/delete/<license_key>', methods=['POST'])
@login_required
def delete_license(license_key):
    db = get_db()
    try:
        deleted = db.delete('licenses', {'licenseKey': license_key})
        if not deleted:
            deleted = db.delete('licenses', {'key': license_key})
        
        if deleted:
            return jsonify({'success': True, 'message': 'Lisans silindi'})
        return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/detail/<license_key>')
@login_required
def license_detail(license_key):
    db = get_db()
    try:
        license_doc = db.find_one('licenses', {'licenseKey': license_key})
        if not license_doc:
            license_doc = db.find_one('licenses', {'key': license_key})
        
        if not license_doc:
            return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
        
        # Serialize MongoDB document to JSON
        from helpers import serialize_doc
        serialized = serialize_doc(license_doc)
        
        return jsonify({'success': True, 'license': serialized})
    except Exception as e:
        print(f"Detail error: {e}")
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/add-time/<license_key>', methods=['POST'])
@login_required
def add_time_license(license_key):
    db = get_db()
    try:
        data = request.get_json()
        days = int(data.get('days', 0))
        
        if days <= 0:
            return jsonify({'success': False, 'message': 'Gecersiz gun sayisi'}), 400
        
        license_doc = db.find_one('licenses', {'licenseKey': license_key})
        if not license_doc:
            license_doc = db.find_one('licenses', {'key': license_key})
        
        if not license_doc:
            return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
        
        current_expires = doc_get(license_doc, 'expiresAt')
        if current_expires:
            new_expires = to_ts(current_expires) + timedelta(days=days)
        else:
            new_expires = datetime.utcnow() + timedelta(days=days)
        
        db.update('licenses', {'licenseKey': license_key}, {'expiresAt': new_expires})
        return jsonify({'success': True, 'message': f'{days} gun eklendi', 'newExpires': new_expires.isoformat()})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/reset-hwid/<license_key>', methods=['POST'])
@login_required
def reset_hwid_license(license_key):
    db = get_db()
    try:
        license_doc = db.find_one('licenses', {'licenseKey': license_key})
        if not license_doc:
            license_doc = db.find_one('licenses', {'key': license_key})
        
        if not license_doc:
            return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
        
        db.update('licenses', {'licenseKey': license_key}, {
            'hwid': None,
            'hwidRegisteredAt': None,
            'hwidChangeCount': 0
        })
        return jsonify({'success': True, 'message': 'HWID sifirlandi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/toggle-denuvo/<license_key>', methods=['POST'])
@login_required
def toggle_denuvo_license(license_key):
    db = get_db()
    try:
        data = request.get_json()
        enabled = bool(data.get('enabled', False))
        
        license_doc = db.find_one('licenses', {'licenseKey': license_key})
        if not license_doc:
            license_doc = db.find_one('licenses', {'key': license_key})
        
        if not license_doc:
            return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
        
        db.update('licenses', {'licenseKey': license_key}, {'denuvoEnabled': enabled})
        return jsonify({'success': True, 'message': f'Denuvo {"aktif" if enabled else "pasif"}'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/destroy/<license_key>', methods=['POST'])
@login_required
def destroy_license(license_key):
    db = get_db()
    try:
        license_doc = db.find_one('licenses', {'licenseKey': license_key})
        if not license_doc:
            license_doc = db.find_one('licenses', {'key': license_key})
        
        if not license_doc:
            return jsonify({'success': False, 'message': 'Lisans bulunamadi'}), 404
        
        if doc_get(license_doc, 'isDestroyed', False):
            return jsonify({'success': False, 'message': 'Lisans zaten imha edilmis'}), 400
        
        db.update('licenses', {'licenseKey': license_key}, {
            'isDestroyed': True,
            'destroyedAt': datetime.utcnow(),
            'destroyedBy': session.get('admin_username'),
            'isActive': False
        })
        return jsonify({'success': True, 'message': 'Lisans imha edildi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/licenses/view/<license_key>')
@login_required
def view_license(license_key):
    db = get_db()
    license_doc = db.find_one('licenses', {'licenseKey': license_key})
    if not license_doc:
        license_doc = db.find_one('licenses', {'key': license_key})
    
    if not license_doc:
        flash('Lisans bulunamadi', 'error')
        return redirect(url_for('licenses'))
    
    return render_template('license_detail.html',
                         admin_username=session.get('admin_username'),
                         license=license_doc)

# ==================== GAMES ====================
@app.route('/games')
@login_required
def games():
    db = get_db()
    premium = list(db.find('premium_games', {}, {'sort': {'name': 1}}))
    denuvo = list(db.find('denuvo_games', {}, {'sort': {'name': 1}}))
    return render_template('games.html',
                         admin_username=session.get('admin_username'),
                         premium_games=premium,
                         denuvo_games=denuvo)

@app.route('/games/add', methods=['POST'])
@login_required
def add_game():
    db = get_db()
    try:
        name = request.form.get('name', '').strip()
        app_id = request.form.get('appId', '').strip()
        
        if not name or not app_id:
            return jsonify({'success': False, 'message': 'Oyun adi ve App ID gerekli'}), 400
        
        game_type = request.form.get('gameType', 'premium')
        collection = 'premium_games' if game_type == 'premium' else 'denuvo_games'
        
        # Check if exists
        existing = db.find_one(collection, {'appId': app_id})
        if existing:
            return jsonify({'success': False, 'message': 'Bu oyun zaten mevcut'}), 400
        
        game_data = {
            'name': name,
            'appId': app_id,
            'imageUrl': request.form.get('imageUrl', '').strip(),
            'description': request.form.get('description', '').strip(),
            'addedAt': datetime.utcnow(),
            'addedBy': session.get('admin_username')
        }
        
        db.insert(collection, game_data)
        return jsonify({'success': True, 'message': 'Oyun basariyla eklendi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/games/edit/<game_type>/<app_id>', methods=['POST'])
@login_required
def edit_game(game_type, app_id):
    db = get_db()
    try:
        collection = 'premium_games' if game_type == 'premium' else 'denuvo_games'
        
        update_data = {
            'name': request.form.get('name', '').strip(),
            'imageUrl': request.form.get('imageUrl', '').strip(),
            'description': request.form.get('description', '').strip()
        }
        
        updated = db.update(collection, {'appId': app_id}, update_data)
        
        if updated:
            return jsonify({'success': True, 'message': 'Oyun guncellendi'})
        return jsonify({'success': False, 'message': 'Oyun bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/games/delete/<game_type>/<app_id>', methods=['POST'])
@login_required
def delete_game(game_type, app_id):
    db = get_db()
    try:
        collection = 'premium_games' if game_type == 'premium' else 'denuvo_games'
        deleted = db.delete(collection, {'appId': app_id})
        
        if deleted:
            return jsonify({'success': True, 'message': 'Oyun silindi'})
        return jsonify({'success': False, 'message': 'Oyun bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

# ==================== SUPPORT ====================
@app.route('/support')
@login_required
def support():
    db = get_db()
    status_filter = request.args.get('status', '')
    
    filter_query = {}
    if status_filter:
        filter_query['status'] = status_filter
    
    tickets = list(db.find('support_tickets', filter_query, {'sort': {'createdAt': -1}}))
    return render_template('support.html',
                         admin_username=session.get('admin_username'),
                         tickets=tickets,
                         current_filter=status_filter)

@app.route('/support/view/<ticket_id>')
@login_required
def view_ticket(ticket_id):
    db = get_db()
    try:
        from bson import ObjectId
        ticket = db.find_one('support_tickets', {'_id': ObjectId(ticket_id)})
        
        if not ticket:
            flash('Talep bulunamadi', 'error')
            return redirect(url_for('support'))
        
        return render_template('ticket_detail.html',
                             admin_username=session.get('admin_username'),
                             ticket=ticket)
    except:
        flash('Gecersiz talep ID', 'error')
        return redirect(url_for('support'))

@app.route('/support/reply/<ticket_id>', methods=['POST'])
@login_required
def reply_ticket(ticket_id):
    db = get_db()
    try:
        from bson import ObjectId
        message = request.form.get('message', '').strip()
        
        if not message:
            return jsonify({'success': False, 'message': 'Mesaj bos olamaz'}), 400
        
        ticket = db.find_one('support_tickets', {'_id': ObjectId(ticket_id)})
        if not ticket:
            return jsonify({'success': False, 'message': 'Talep bulunamadi'}), 404
        
        replies = doc_get(ticket, 'replies', [])
        replies.append({
            'message': message,
            'sender': 'admin',
            'senderName': session.get('admin_username'),
            'timestamp': datetime.utcnow()
        })
        
        db.update('support_tickets', 
                 {'_id': ObjectId(ticket_id)},
                 {'replies': replies, 'status': 'replied', 'lastReplyAt': datetime.utcnow()})
        
        return jsonify({'success': True, 'message': 'Cevap gonderildi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/support/close/<ticket_id>', methods=['POST'])
@login_required
def close_ticket(ticket_id):
    db = get_db()
    try:
        from bson import ObjectId
        updated = db.update('support_tickets',
                          {'_id': ObjectId(ticket_id)},
                          {'status': 'closed', 'closedAt': datetime.utcnow(), 'closedBy': session.get('admin_username')})
        
        if updated:
            return jsonify({'success': True, 'message': 'Talep kapatildi'})
        return jsonify({'success': False, 'message': 'Talep bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

# ==================== RESELLERS ====================
@app.route('/resellers')
@login_required
def resellers():
    db = get_db()
    resellers_list = list(db.find('resellers', {}, {'sort': {'createdAt': -1}}))
    
    # Calculate license count for each reseller
    for reseller in resellers_list:
        reseller_id = doc_get(reseller, 'resellerId', '')
        if reseller_id:
            reseller['licenseCount'] = db.count('licenses', {'resellerId': reseller_id})
            reseller['activeLicenseCount'] = db.count('licenses', {'resellerId': reseller_id, 'isActive': True})
    
    return render_template('resellers.html',
                         admin_username=session.get('admin_username'),
                         resellers=resellers_list)

@app.route('/resellers/add', methods=['POST'])
@login_required
def add_reseller():
    db = get_db()
    try:
        reseller_id = request.form.get('resellerId', '').strip()
        name = request.form.get('name', '').strip()
        
        if not reseller_id or not name:
            return jsonify({'success': False, 'message': 'Bayi ID ve isim gerekli'}), 400
        
        existing = db.find_one('resellers', {'resellerId': reseller_id})
        if existing:
            return jsonify({'success': False, 'message': 'Bu bayi ID zaten mevcut'}), 400
        
        reseller_data = {
            'resellerId': reseller_id,
            'name': name,
            'email': request.form.get('email', '').strip(),
            'phone': request.form.get('phone', '').strip(),
            'isActive': True,
            'createdAt': datetime.utcnow(),
            'createdBy': session.get('admin_username')
        }
        
        db.insert('resellers', reseller_data)
        return jsonify({'success': True, 'message': 'Bayi basariyla eklendi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/premium-games')
@login_required
def premium_games():
    db = get_db()
    games = list(db.find('premium_games', {}))
    return render_template('premium_games.html', 
                         admin_username=session.get('admin_username'),
                         games=games)

@app.route('/premium-games/add', methods=['POST'])
@login_required
def add_premium_game():
    db = get_db()
    try:
        game_id = request.form.get('gameId', '').strip()
        game_name = request.form.get('gameName', '').strip()
        
        if not game_id or not game_name:
            return jsonify({'success': False, 'message': 'Oyun ID ve isim gerekli'}), 400
        
        existing = db.find_one('premium_games', {'gameId': game_id})
        if existing:
            return jsonify({'success': False, 'message': 'Bu oyun zaten mevcut'}), 400
        
        game_data = {
            'gameId': game_id,
            'gameName': game_name,
            'addedAt': datetime.utcnow(),
            'addedBy': session.get('admin_username')
        }
        
        db.insert('premium_games', game_data)
        return jsonify({'success': True, 'message': 'Oyun eklendi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/premium-games/delete/<game_id>', methods=['POST'])
@login_required
def delete_premium_game(game_id):
    db = get_db()
    try:
        result = db.delete('premium_games', {'gameId': game_id})
        if result.deleted_count > 0:
            return jsonify({'success': True, 'message': 'Oyun silindi'})
        return jsonify({'success': False, 'message': 'Oyun bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/denuvo-games')
@login_required
def denuvo_games():
    db = get_db()
    games = list(db.find('denuvo_games', {}))
    return render_template('denuvo_games.html', 
                         admin_username=session.get('admin_username'),
                         games=games)

@app.route('/denuvo-games/add', methods=['POST'])
@login_required
def add_denuvo_game():
    db = get_db()
    try:
        game_id = request.form.get('gameId', '').strip()
        game_name = request.form.get('gameName', '').strip()
        
        if not game_id or not game_name:
            return jsonify({'success': False, 'message': 'Oyun ID ve isim gerekli'}), 400
        
        existing = db.find_one('denuvo_games', {'gameId': game_id})
        if existing:
            return jsonify({'success': False, 'message': 'Bu oyun zaten mevcut'}), 400
        
        game_data = {
            'gameId': game_id,
            'gameName': game_name,
            'addedAt': datetime.utcnow(),
            'addedBy': session.get('admin_username')
        }
        
        db.insert('denuvo_games', game_data)
        return jsonify({'success': True, 'message': 'Denuvo oyunu eklendi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/denuvo-games/delete/<game_id>', methods=['POST'])
@login_required
def delete_denuvo_game(game_id):
    db = get_db()
    try:
        result = db.delete('denuvo_games', {'gameId': game_id})
        if result.deleted_count > 0:
            return jsonify({'success': True, 'message': 'Denuvo oyunu silindi'})
        return jsonify({'success': False, 'message': 'Oyun bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/manual-games')
@login_required
def manual_games():
    db = get_db()
    games = list(db.find('manual_games', {}))
    return render_template('manual_games.html', 
                         admin_username=session.get('admin_username'),
                         games=games)

@app.route('/manual-games/add', methods=['POST'])
@login_required
def add_manual_game():
    db = get_db()
    try:
        app_id = request.form.get('appId', '').strip()
        game_name = request.form.get('gameName', '').strip()
        
        if not app_id or not game_name:
            return jsonify({'success': False, 'message': 'Oyun ID ve isim gerekli'}), 400
        
        # Check if file exists
        if 'gameFile' not in request.files:
            return jsonify({'success': False, 'message': 'ZIP dosyasi gerekli'}), 400
        
        file = request.files['gameFile']
        if file.filename == '':
            return jsonify({'success': False, 'message': 'Dosya secilmedi'}), 400
        
        if not file.filename.endswith('.zip'):
            return jsonify({'success': False, 'message': 'Sadece ZIP dosyalari yuklenebilir'}), 400
        
        # Check if game already exists
        existing = db.find_one('manual_games', {'appId': app_id})
        if existing:
            return jsonify({'success': False, 'message': 'Bu oyun ID zaten mevcut'}), 400
        
        # Save file to GridFS
        from gridfs import GridFS
        fs = GridFS(db.db)
        file_id = fs.put(
            file.read(),
            filename=file.filename,
            content_type='application/zip',
            appId=app_id,
            gameName=game_name
        )
        
        game_data = {
            'appId': app_id,
            'gameName': game_name,
            'fileId': file_id,
            'fileName': file.filename,
            'fileSize': file.content_length or 0,
            'addedAt': datetime.utcnow(),
            'addedBy': session.get('admin_username')
        }
        
        db.insert('manual_games', game_data)
        return jsonify({'success': True, 'message': 'Manuel oyun yuklendi'})
    except Exception as e:
        print(f"Manual game add error: {e}")
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/manual-games/delete/<app_id>', methods=['POST'])
@login_required
def delete_manual_game(app_id):
    db = get_db()
    try:
        # Find game first to get fileId
        game = db.find_one('manual_games', {'appId': app_id})
        if not game:
            return jsonify({'success': False, 'message': 'Oyun bulunamadi'}), 404
        
        # Delete file from GridFS if exists
        if 'fileId' in game:
            try:
                from gridfs import GridFS
                fs = GridFS(db.db)
                fs.delete(game['fileId'])
            except Exception as e:
                print(f"GridFS delete error: {e}")
        
        # Delete game record
        result = db.delete('manual_games', {'appId': app_id})
        if result.deleted_count > 0:
            return jsonify({'success': True, 'message': 'Manuel oyun silindi'})
        return jsonify({'success': False, 'message': 'Oyun silinemedi'}), 500
    except Exception as e:
        print(f"Delete manual game error: {e}")
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/manual-games/download/<app_id>')
@login_required
def download_manual_game(app_id):
    db = get_db()
    try:
        game = db.find_one('manual_games', {'appId': app_id})
        if not game or 'fileId' not in game:
            return jsonify({'success': False, 'message': 'Oyun bulunamadi'}), 404
        
        from gridfs import GridFS
        from flask import send_file
        import io
        
        fs = GridFS(db.db)
        grid_out = fs.get(game['fileId'])
        
        return send_file(
            io.BytesIO(grid_out.read()),
            mimetype='application/zip',
            as_attachment=True,
            download_name=game['fileName']
        )
    except Exception as e:
        print(f"Download manual game error: {e}")
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/bypass-games')
@login_required
def bypass_games():
    db = get_db()
    packages = list(db.find('bypass_packages', {}))
    return render_template('bypass_games.html', 
                         admin_username=session.get('admin_username'),
                         packages=packages)

@app.route('/bypass-games/add', methods=['POST'])
@login_required
def add_bypass_package():
    db = get_db()
    try:
        data = request.get_json()
        package_name = data.get('packageName', '').strip()
        version = data.get('version', '').strip()
        download_url = data.get('downloadUrl', '').strip()
        
        if not package_name or not version or not download_url:
            return jsonify({'success': False, 'message': 'Paket ismi, versiyon ve link gerekli'}), 400
        
        package_data = {
            'packageName': package_name,
            'version': version,
            'downloadUrl': download_url,
            'description': data.get('description', '').strip(),
            'addedAt': datetime.utcnow(),
            'addedBy': session.get('admin_username')
        }
        
        db.insert('bypass_packages', package_data)
        return jsonify({'success': True, 'message': 'Bypass paketi eklendi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/bypass-games/delete/<package_id>', methods=['POST'])
@login_required
def delete_bypass_package(package_id):
    db = get_db()
    try:
        from bson import ObjectId
        result = db.delete('bypass_packages', {'_id': ObjectId(package_id)})
        if result.deleted_count > 0:
            return jsonify({'success': True, 'message': 'Bypass paketi silindi'})
        return jsonify({'success': False, 'message': 'Paket bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/announcements')
@login_required
def announcements():
    db = get_db()
    announcements_list = list(db.find('announcements', {}))
    return render_template('announcements.html', 
                         admin_username=session.get('admin_username'),
                         announcements=announcements_list)

@app.route('/announcements/add', methods=['POST'])
@login_required
def add_announcement():
    db = get_db()
    try:
        data = request.get_json()
        title = data.get('title', '').strip()
        body = data.get('body', '').strip()
        
        if not title or not body:
            return jsonify({'success': False, 'message': 'Baslik ve icerik gerekli'}), 400
        
        announcement_data = {
            'title': title,
            'body': body,
            'imageUrl': data.get('imageUrl', '').strip() or None,
            'isActive': data.get('isActive', True),
            'createdAt': datetime.utcnow(),
            'createdBy': session.get('admin_username')
        }
        
        db.insert('announcements', announcement_data)
        return jsonify({'success': True, 'message': 'Duyuru olusturuldu'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/announcements/toggle/<announcement_id>', methods=['POST'])
@login_required
def toggle_announcement(announcement_id):
    db = get_db()
    try:
        from bson import ObjectId
        print(f"[Toggle Announcement] ID received: {announcement_id}")
        
        announcement = db.find_one('announcements', {'_id': ObjectId(announcement_id)})
        if not announcement:
            print(f"[Toggle Announcement] Not found: {announcement_id}")
            return jsonify({'success': False, 'message': 'Duyuru bulunamadi'}), 404
        
        current_status = announcement.get('isActive', False)
        new_status = not current_status
        print(f"[Toggle Announcement] Current: {current_status}, New: {new_status}")
        
        update_result = db.update('announcements', {'_id': ObjectId(announcement_id)}, {'$set': {'isActive': new_status}})
        print(f"[Toggle Announcement] Update result: {update_result.modified_count} modified")
        
        return jsonify({'success': True, 'message': 'Durum guncellendi', 'newStatus': new_status})
    except Exception as e:
        print(f"[Toggle Announcement] Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/announcements/delete/<announcement_id>', methods=['POST'])
@login_required
def delete_announcement(announcement_id):
    db = get_db()
    try:
        from bson import ObjectId
        result = db.delete('announcements', {'_id': ObjectId(announcement_id)})
        if result.deleted_count > 0:
            return jsonify({'success': True, 'message': 'Duyuru silindi'})
        return jsonify({'success': False, 'message': 'Duyuru bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/updates')
@login_required
def updates():
    db = get_db()
    updates_list = list(db.find('updates', {}))
    return render_template('updates.html', 
                         admin_username=session.get('admin_username'),
                         updates=updates_list)

@app.route('/updates/add', methods=['POST'])
@login_required
def add_update():
    db = get_db()
    try:
        data = request.get_json()
        version = data.get('version', '').strip()
        download_url = data.get('downloadUrl', '').strip()
        
        if not version or not download_url:
            return jsonify({'success': False, 'message': 'Versiyon ve indirme linki gerekli'}), 400
        
        update_data = {
            'version': version,
            'downloadUrl': download_url,
            'changelog': data.get('changelog', '').strip(),
            'isMandatory': data.get('isMandatory', False),
            'createdAt': datetime.utcnow(),
            'createdBy': session.get('admin_username')
        }
        
        db.insert('updates', update_data)
        return jsonify({'success': True, 'message': 'Guncelleme eklendi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/updates/delete/<update_id>', methods=['POST'])
@login_required
def delete_update(update_id):
    db = get_db()
    try:
        from bson import ObjectId
        result = db.delete('updates', {'_id': ObjectId(update_id)})
        if result.deleted_count > 0:
            return jsonify({'success': True, 'message': 'Guncelleme silindi'})
        return jsonify({'success': False, 'message': 'Guncelleme bulunamadi'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/support')
@login_required
def support_tickets():
    db = get_db()
    tickets = list(db.find('support_tickets', {}))
    return render_template('support.html', 
                         admin_username=session.get('admin_username'),
                         tickets=tickets)

@app.route('/support/detail/<ticket_id>')
@login_required
def support_ticket_detail(ticket_id):
    db = get_db()
    try:
        from bson import ObjectId
        ticket = db.find_one('support_tickets', {'_id': ObjectId(ticket_id)})
        if not ticket:
            return jsonify({'success': False, 'message': 'Destek talebi bulunamadi'}), 404
        
        serialized = serialize_doc(ticket)
        return jsonify({'success': True, 'ticket': serialized})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/support/reply/<ticket_id>', methods=['POST'])
@login_required
def support_reply(ticket_id):
    db = get_db()
    try:
        from bson import ObjectId
        data = request.get_json()
        message = data.get('message', '').strip()
        
        if not message:
            return jsonify({'success': False, 'message': 'Mesaj gerekli'}), 400
        
        ticket = db.find_one('support_tickets', {'_id': ObjectId(ticket_id)})
        if not ticket:
            return jsonify({'success': False, 'message': 'Destek talebi bulunamadi'}), 404
        
        messages = ticket.get('messages', [])
        messages.append({
            'sender': 'admin',
            'message': message,
            'timestamp': datetime.utcnow()
        })
        
        db.update('support_tickets', 
                 {'_id': ObjectId(ticket_id)}, 
                 {'$set': {'messages': messages, 'status': 'accepted'}})
        
        return jsonify({'success': True, 'message': 'Yanit gonderildi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.route('/support/close/<ticket_id>', methods=['POST'])
@login_required
def support_close(ticket_id):
    db = get_db()
    try:
        from bson import ObjectId
        db.update('support_tickets', 
                 {'_id': ObjectId(ticket_id)}, 
                 {'$set': {'status': 'closed'}})
        return jsonify({'success': True, 'message': 'Talep kapatildi'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'Hata: {str(e)}'}), 500

@app.template_filter('format_datetime')
def format_datetime_filter(value, fmt='%d.%m.%Y %H:%M'):
    return format_date(value, fmt)

@app.template_filter('status_badge')
def status_badge_filter(status):
    return get_status_badge(status)

if __name__ == '__main__':
    print("=" * 60)
    print("  Xcrover Admin Panel")
    print("=" * 60)
    port = int(os.environ.get('PORT', 5000))
    print(f"  URL: http://127.0.0.1:{port}")
    print("  Kullanici: admin")
    print("  Sifre: admin123")
    print("=" * 60)
    app.run(debug=False, host='0.0.0.0', port=port, threaded=True)
