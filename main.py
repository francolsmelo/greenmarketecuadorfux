import os
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from models import db, Product, AdminUser, SiteConfig, User, Order, OrderItem, PaymentMethod, PayPalConfig, BancoPichincha
from functools import wraps
from PIL import Image
import paypalrestsdk
from flask_mail import Mail, Message


app = Flask(__name__)

if not os.environ.get("SESSION_SECRET"):
    raise ValueError("SESSION_SECRET environment variable must be set")

app.secret_key = os.environ.get("SESSION_SECRET")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL")

app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 587))
app.config['MAIL_USE_TLS'] = os.environ.get('MAIL_USE_TLS', 'True') == 'True'
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD')
app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_DEFAULT_SENDER', 'noreply@greenmarket.com')

mail = Mail(app)

@app.after_request
def add_header(response):
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, post-check=0, pre-check=0, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '-1'
    return response
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_recycle": 300,
    "pool_pre_ping": True,
}
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
app.config['UPLOAD_FOLDER'] = 'static/uploads'

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

db.init_app(app)

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs('static/css', exist_ok=True)
os.makedirs('static/js', exist_ok=True)
os.makedirs('templates', exist_ok=True)

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'admin_logged_in' not in session:
            flash('Por favor inicia sesión para acceder al panel de administración', 'error')
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated_function

def get_cart():
    if 'cart' not in session:
        session['cart'] = {}
    return session['cart']

def get_cart_total():
    cart = get_cart()
    total = 0
    for product_id, item in cart.items():
        total += item['price'] * item['quantity']
    return total

def get_cart_count():
    cart = get_cart()
    return sum(item['quantity'] for item in cart.values())

@app.route('/')
def index():
    products = Product.query.all()
    return render_template('index.html', products=products, cart_count=get_cart_count())

@app.route('/product/<int:product_id>')
def product_detail(product_id):
    product = Product.query.get_or_404(product_id)
    cart_count = get_cart_count()
    return render_template('product_detail.html', product=product, cart_count=cart_count)

@app.route('/cart/add/<int:product_id>', methods=['POST'])
def add_to_cart(product_id):
    product = Product.query.get_or_404(product_id)
    
    try:
        quantity = int(request.form.get('quantity', 1))
    except (ValueError, TypeError):
        flash('Cantidad inválida', 'error')
        return redirect(url_for('product_detail', product_id=product_id))
    
    if quantity <= 0:
        flash('La cantidad debe ser mayor a cero', 'error')
        return redirect(url_for('product_detail', product_id=product_id))
    
    if product.stock < quantity:
        flash(f'Solo hay {product.stock} unidades disponibles', 'error')
        return redirect(url_for('product_detail', product_id=product_id))
    
    cart = get_cart()
    product_id_str = str(product_id)
    
    if product_id_str in cart:
        new_quantity = cart[product_id_str]['quantity'] + quantity
        if new_quantity > product.stock:
            flash(f'Solo hay {product.stock} unidades disponibles', 'error')
            return redirect(url_for('product_detail', product_id=product_id))
        cart[product_id_str]['quantity'] = new_quantity
    else:
        cart[product_id_str] = {
            'name': product.name,
            'price': product.price,
            'quantity': quantity,
            'image': product.image_filename
        }
    
    session['cart'] = cart
    flash(f'{product.name} agregado al carrito', 'success')
    return redirect(url_for('view_cart'))

@app.route('/cart')
def view_cart():
    cart = get_cart()
    cart_items = []
    total = 0
    
    for product_id, item in cart.items():
        product = Product.query.get(int(product_id))
        if product:
            item_total = item['price'] * item['quantity']
            cart_items.append({
                'product_id': product_id,
                'product': product,
                'quantity': item['quantity'],
                'price': item['price'],
                'subtotal': item_total
            })
            total += item_total
    
    return render_template('cart.html', cart_items=cart_items, total=total, cart_count=get_cart_count())

@app.route('/cart/update/<int:product_id>', methods=['POST'])
def update_cart(product_id):
    product = Product.query.get_or_404(product_id)
    
    try:
        quantity = int(request.form.get('quantity', 1))
    except (ValueError, TypeError):
        flash('Cantidad inválida', 'error')
        return redirect(url_for('view_cart'))
    
    cart = get_cart()
    product_id_str = str(product_id)
    
    if quantity <= 0:
        if product_id_str in cart:
            del cart[product_id_str]
        flash('Producto eliminado del carrito', 'success')
    elif quantity > product.stock:
        flash(f'Solo hay {product.stock} unidades disponibles', 'error')
    else:
        if product_id_str in cart:
            cart[product_id_str]['quantity'] = quantity
        flash('Carrito actualizado', 'success')
    
    session['cart'] = cart
    return redirect(url_for('view_cart'))

@app.route('/cart/remove/<int:product_id>', methods=['POST'])
def remove_from_cart(product_id):
    cart = get_cart()
    product_id_str = str(product_id)
    
    if product_id_str in cart:
        del cart[product_id_str]
        session['cart'] = cart
        flash('Producto eliminado del carrito', 'success')
    
    return redirect(url_for('view_cart'))

@app.route('/cart/clear', methods=['POST'])
def clear_cart():
    session['cart'] = {}
    flash('Carrito vaciado', 'success')
    return redirect(url_for('index'))

@app.route('/contact', methods=['GET', 'POST'])
def contact():
    if request.method == 'POST':
        try:
            if not os.environ.get('MAIL_USERNAME') or not os.environ.get('MAIL_PASSWORD'):
                flash('La configuración de email no está completa. Por favor contacta al administrador directamente por teléfono.', 'error')
                return render_template('contact.html', cart_count=get_cart_count())
            
            name = request.form.get('name', '').strip()
            email = request.form.get('email', '').strip()
            phone = request.form.get('phone', '').strip()
            subject = request.form.get('subject', '').strip()
            message_text = request.form.get('message', '').strip()
            
            if not name or not email or not subject or not message_text:
                flash('Por favor completa todos los campos obligatorios', 'error')
                return render_template('contact.html', cart_count=get_cart_count())
            
            msg = Message(
                subject=f"[GreenMarket] {subject}",
                recipients=['klinfra@yahoo.com'],
                reply_to=email
            )
            
            msg.body = f"""
Nuevo mensaje de contacto desde GreenMarket Ecuador

Nombre: {name}
Email: {email}
Teléfono: {phone if phone else 'No proporcionado'}

Asunto: {subject}

Mensaje:
{message_text}

---
Este mensaje fue enviado desde el formulario de contacto de GreenMarket Ecuador.
            """
            
            msg.html = f"""
<h2>Nuevo mensaje de contacto desde GreenMarket Ecuador</h2>

<p><strong>Nombre:</strong> {name}</p>
<p><strong>Email:</strong> <a href="mailto:{email}">{email}</a></p>
<p><strong>Teléfono:</strong> {phone if phone else 'No proporcionado'}</p>

<h3>Asunto: {subject}</h3>

<div style="padding: 20px; background-color: #f5f5f5; border-left: 4px solid #2d7a3e;">
    <p style="white-space: pre-wrap;">{message_text}</p>
</div>

<hr>
<p style="color: #666; font-size: 12px;">Este mensaje fue enviado desde el formulario de contacto de GreenMarket Ecuador.</p>
            """
            
            mail.send(msg)
            flash('¡Tu mensaje ha sido enviado exitosamente! Te responderemos pronto.', 'success')
            return redirect(url_for('contact'))
            
        except Exception as e:
            error_msg = str(e)
            if '535' in error_msg or 'Username and Password not accepted' in error_msg:
                flash('Error de autenticación de email. El administrador debe configurar una App Password de Gmail. Por favor contacta directamente por teléfono.', 'error')
            elif 'MAIL_USERNAME' in error_msg or 'MAIL_PASSWORD' in error_msg:
                flash('La configuración de email no está completa. Por favor contacta al administrador por teléfono.', 'error')
            else:
                flash(f'Error al enviar el mensaje. Por favor contacta directamente por teléfono o email.', 'error')
            return render_template('contact.html', cart_count=get_cart_count())
    
    return render_template('contact.html', cart_count=get_cart_count())

@app.route('/checkout')
def checkout():
    cart = get_cart()
    if not cart:
        flash('Tu carrito está vacío', 'error')
        return redirect(url_for('index'))
    
    cart_items = []
    total = 0
    
    for product_id, item in cart.items():
        product = Product.query.get(int(product_id))
        if product:
            if product.stock < item['quantity']:
                flash(f'{product.name}: Solo hay {product.stock} unidades disponibles', 'error')
                return redirect(url_for('view_cart'))
            
            item_total = item['price'] * item['quantity']
            cart_items.append({
                'product_id': product_id,
                'product': product,
                'quantity': item['quantity'],
                'price': item['price'],
                'subtotal': item_total
            })
            total += item_total
    
    payment_methods = PaymentMethod.query.filter_by(enabled=True).order_by(PaymentMethod.display_order).all()
    return render_template('checkout.html', cart_items=cart_items, total=total, payment_methods=payment_methods, cart_count=get_cart_count())

@app.route('/create-paypal-order', methods=['POST'])
def create_paypal_order():
    try:
        paypal_config = PayPalConfig.query.first()
        if not paypal_config or not paypal_config.client_id or not paypal_config.client_secret:
            flash('La configuración de PayPal no está completa. Por favor contacta al administrador.', 'error')
            return redirect(url_for('checkout'))
        
        paypalrestsdk.configure({
            "mode": paypal_config.mode,
            "client_id": paypal_config.client_id,
            "client_secret": paypal_config.client_secret
        })
        
        cart = get_cart()
        if not cart:
            flash('Tu carrito está vacío', 'error')
            return redirect(url_for('index'))
        
        items = []
        total = 0
        
        for product_id, item in cart.items():
            product = Product.query.get(int(product_id))
            if product and product.stock >= item['quantity']:
                item_total = item['price'] * item['quantity']
                items.append({
                    "name": product.name,
                    "sku": str(product.id),
                    "price": f"{item['price']:.2f}",
                    "currency": "USD",
                    "quantity": item['quantity']
                })
                total += item_total
        
        if not items:
            flash('No hay productos disponibles en tu carrito', 'error')
            return redirect(url_for('view_cart'))
        
        domain_url = request.host_url.rstrip('/')
        
        payment = paypalrestsdk.Payment({
            "intent": "sale",
            "payer": {
                "payment_method": "paypal"
            },
            "redirect_urls": {
                "return_url": domain_url + url_for('execute_paypal_payment'),
                "cancel_url": domain_url + url_for('payment_cancel')
            },
            "transactions": [{
                "item_list": {
                    "items": items
                },
                "amount": {
                    "total": f"{total:.2f}",
                    "currency": "USD"
                },
                "description": "Compra en GreenMarket Ecuador"
            }]
        })
        
        if payment.create():
            for link in payment.links:
                if link.rel == "approval_url":
                    return redirect(str(link.href))
        else:
            flash(f'Error al crear el pago de PayPal: {payment.error}', 'error')
            return redirect(url_for('checkout'))
            
    except Exception as e:
        flash(f'Error al procesar el pago con PayPal: {str(e)}', 'error')
        return redirect(url_for('checkout'))

@app.route('/execute-paypal-payment')
def execute_paypal_payment():
    payment_id = request.args.get('paymentId')
    payer_id = request.args.get('PayerID')
    
    try:
        payment = paypalrestsdk.Payment.find(payment_id)
        
        if payment.execute({"payer_id": payer_id}):
            cart = get_cart()
            for product_id, item in cart.items():
                product = Product.query.get(int(product_id))
                if product and product.stock >= item['quantity']:
                    product.stock -= item['quantity']
            
            db.session.commit()
            session['cart'] = {}
            flash('¡Pago completado exitosamente con PayPal!', 'success')
            return redirect(url_for('payment_success'))
        else:
            flash(f'Error al ejecutar el pago: {payment.error}', 'error')
            return redirect(url_for('payment_cancel'))
    except Exception as e:
        flash(f'Error: {str(e)}', 'error')
        return redirect(url_for('payment_cancel'))

@app.route('/paypal/webhook', methods=['POST'])
def paypal_webhook():
    try:
        webhook_data = request.get_json()
        event_type = webhook_data.get('event_type')
        
        if event_type == 'PAYMENT.SALE.COMPLETED':
            payment_id = webhook_data.get('resource', {}).get('parent_payment')
            flash('Pago de PayPal confirmado', 'success')
        
        return jsonify({'status': 'success'}), 200
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 400

@app.route('/create-banco-pichincha-order', methods=['POST'])
def create_banco_pichincha_order():
    try:
        banco_config = BancoPichincha.query.first()
        if not banco_config or not banco_config.enabled:
            flash('La configuración de Banco Pichincha no está completa. Por favor contacta al administrador.', 'error')
            return redirect(url_for('checkout'))
        
        cart = get_cart()
        if not cart:
            flash('Tu carrito está vacío', 'error')
            return redirect(url_for('index'))
        
        total = get_cart_total()
        
        order_data = {
            'merchant_id': banco_config.merchant_id,
            'amount': f"{total:.2f}",
            'currency': 'USD',
            'callback_url': banco_config.callback_url,
            'items': []
        }
        
        for product_id, item in cart.items():
            product = Product.query.get(int(product_id))
            if product and product.stock >= item['quantity']:
                order_data['items'].append({
                    'name': product.name,
                    'quantity': item['quantity'],
                    'price': f"{item['price']:.2f}"
                })
        
        session['pending_banco_order'] = {
            'total': total,
            'items': cart
        }
        
        flash('Por favor completa el pago a través del Botón de Pago de Banco Pichincha. Una vez completado, serás redirigido aquí.', 'info')
        return render_template('banco_pichincha_payment.html', order_data=order_data, banco_config=banco_config)
            
    except Exception as e:
        flash(f'Error al procesar el pago con Banco Pichincha: {str(e)}', 'error')
        return redirect(url_for('checkout'))

@app.route('/banco-pichincha/callback', methods=['POST'])
def banco_pichincha_callback():
    try:
        banco_config = BancoPichincha.query.first()
        if not banco_config or not banco_config.enabled:
            flash('Configuración de Banco Pichincha no disponible', 'error')
            return redirect(url_for('payment_cancel'))
        
        if not banco_config.api_secret or banco_config.api_secret.strip() == '':
            flash('Error de configuración: API Secret no configurado. Contacte al administrador.', 'error')
            return redirect(url_for('payment_cancel'))
        
        transaction_id = request.form.get('transactionId')
        status = request.form.get('status')
        signature = request.form.get('signature')
        amount = request.form.get('amount')
        timestamp = request.form.get('timestamp')
        
        if not all([transaction_id, status, signature, amount, timestamp]):
            flash('Solicitud inválida: faltan parámetros requeridos', 'error')
            return redirect(url_for('payment_cancel'))
        
        if 'pending_banco_order' not in session:
            flash('No hay orden pendiente', 'error')
            return redirect(url_for('payment_cancel'))
        
        expected_amount = session['pending_banco_order']['total']
        
        import hmac
        import hashlib
        payload = f"{transaction_id}{status}{amount}{timestamp}"
        expected_signature = hmac.new(
            banco_config.api_secret.encode(),
            payload.encode(),
            hashlib.sha256
        ).hexdigest()
        
        if not hmac.compare_digest(signature, expected_signature):
            flash('Solicitud no autorizada: firma inválida', 'error')
            return redirect(url_for('payment_cancel'))
        
        if float(amount) != expected_amount:
            flash('Error: monto no coincide con la orden', 'error')
            return redirect(url_for('payment_cancel'))
        
        if status == 'approved' or status == 'success':
            if 'pending_banco_order' in session:
                cart = session['pending_banco_order']['items']
                for product_id, item in cart.items():
                    product = Product.query.get(int(product_id))
                    if product and product.stock >= item['quantity']:
                        product.stock -= item['quantity']
                
                db.session.commit()
                session.pop('pending_banco_order', None)
                session['cart'] = {}
                flash('¡Pago completado exitosamente con Banco Pichincha!', 'success')
                return redirect(url_for('payment_success'))
        
        flash('El pago fue cancelado o no se completó', 'error')
        return redirect(url_for('payment_cancel'))
            
    except Exception as e:
        flash(f'Error al procesar la respuesta del banco: {str(e)}', 'error')
        return redirect(url_for('payment_cancel'))

@app.route('/payment/success')
def payment_success():
    return render_template('payment_success.html')

@app.route('/payment/cancel')
def payment_cancel():
    return render_template('payment_cancel.html')

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        
        if not username or not password:
            flash('Por favor ingresa usuario y contraseña', 'error')
            return render_template('admin_login.html')
        
        admin = AdminUser.query.filter_by(username=username).first()
        
        if admin and check_password_hash(admin.password, password):
            session['admin_logged_in'] = True
            session['admin_username'] = username
            session['admin_id'] = admin.id
            flash('¡Bienvenido al panel de administración!', 'success')
            return redirect(url_for('admin_dashboard'))
        else:
            flash('Credenciales incorrectas', 'error')
    
    return render_template('admin_login.html')

@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_logged_in', None)
    session.pop('admin_username', None)
    flash('Sesión cerrada correctamente', 'success')
    return redirect(url_for('index'))

@app.route('/admin')
@login_required
def admin_dashboard():
    products = Product.query.all()
    return render_template('admin_dashboard.html', products=products)

@app.route('/admin/product/add', methods=['GET', 'POST'])
@login_required
def admin_add_product():
    if request.method == 'POST':
        try:
            name = request.form.get('name', '').strip()
            description = request.form.get('description', '').strip()
            
            if not name or not description:
                flash('El nombre y la descripción son obligatorios', 'error')
                return render_template('admin_add_product.html')
            
            try:
                price = float(request.form.get('price', 0))
                stock = int(request.form.get('stock', 0))
            except (ValueError, TypeError):
                flash('Precio y stock deben ser valores numéricos válidos', 'error')
                return render_template('admin_add_product.html')
            
            if price < 0 or stock < 0:
                flash('El precio y stock no pueden ser negativos', 'error')
                return render_template('admin_add_product.html')
            
            image_filename = None
            if 'image' in request.files:
                file = request.files['image']
                if file and file.filename and allowed_file(file.filename):
                    try:
                        filename = secure_filename(file.filename)
                        timestamp = str(int(os.times()[4] * 1000))
                        filename = f"{timestamp}_{filename}"
                        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                        
                        img = Image.open(file.stream)
                        img.thumbnail((800, 800))
                        img.save(filepath, optimize=True, quality=85)
                        
                        image_filename = filename
                    except Exception as e:
                        flash(f'Error al procesar la imagen: {str(e)}', 'error')
                        return render_template('admin_add_product.html')
            
            product = Product()
            product.name = name
            product.description = description
            product.price = price
            product.stock = stock
            product.image_filename = image_filename
            
            db.session.add(product)
            db.session.commit()
            
            flash('Producto agregado exitosamente', 'success')
            return redirect(url_for('admin_dashboard'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al agregar el producto: {str(e)}', 'error')
            return render_template('admin_add_product.html')
    
    return render_template('admin_add_product.html')

@app.route('/admin/product/edit/<int:product_id>', methods=['GET', 'POST'])
@login_required
def admin_edit_product(product_id):
    product = Product.query.get_or_404(product_id)
    
    if request.method == 'POST':
        try:
            name = request.form.get('name', '').strip()
            description = request.form.get('description', '').strip()
            
            if not name or not description:
                flash('El nombre y la descripción son obligatorios', 'error')
                return render_template('admin_edit_product.html', product=product)
            
            try:
                price = float(request.form.get('price', 0))
                stock = int(request.form.get('stock', 0))
            except (ValueError, TypeError):
                flash('Precio y stock deben ser valores numéricos válidos', 'error')
                return render_template('admin_edit_product.html', product=product)
            
            if price < 0 or stock < 0:
                flash('El precio y stock no pueden ser negativos', 'error')
                return render_template('admin_edit_product.html', product=product)
            
            product.name = name
            product.description = description
            product.price = price
            product.stock = stock
            
            if 'image' in request.files:
                file = request.files['image']
                if file and file.filename and allowed_file(file.filename):
                    try:
                        if product.image_filename:
                            old_path = os.path.join(app.config['UPLOAD_FOLDER'], product.image_filename)
                            if os.path.exists(old_path):
                                os.remove(old_path)
                        
                        filename = secure_filename(file.filename)
                        timestamp = str(int(os.times()[4] * 1000))
                        filename = f"{timestamp}_{filename}"
                        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                        
                        img = Image.open(file.stream)
                        img.thumbnail((800, 800))
                        img.save(filepath, optimize=True, quality=85)
                        
                        product.image_filename = filename
                    except Exception as e:
                        flash(f'Error al procesar la imagen: {str(e)}', 'error')
                        return render_template('admin_edit_product.html', product=product)
            
            db.session.commit()
            flash('Producto actualizado exitosamente', 'success')
            return redirect(url_for('admin_dashboard'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar el producto: {str(e)}', 'error')
            return render_template('admin_edit_product.html', product=product)
    
    return render_template('admin_edit_product.html', product=product)

@app.route('/admin/product/delete/<int:product_id>', methods=['POST'])
@login_required
def admin_delete_product(product_id):
    product = Product.query.get_or_404(product_id)
    
    if product.image_filename:
        image_path = os.path.join(app.config['UPLOAD_FOLDER'], product.image_filename)
        if os.path.exists(image_path):
            os.remove(image_path)
    
    db.session.delete(product)
    db.session.commit()
    
    flash('Producto eliminado exitosamente', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/customization', methods=['GET', 'POST'])
@login_required
def admin_customization():
    if request.method == 'POST':
        try:
            primary_color = request.form.get('primary_color', '#2d7a3e')
            secondary_color = request.form.get('secondary_color', '#4caf50')
            light_color = request.form.get('light_color', '#81c784')
            bg_color = request.form.get('bg_color', '#f5f5f5')
            
            configs = {
                'primary_color': primary_color,
                'secondary_color': secondary_color,
                'light_color': light_color,
                'bg_color': bg_color
            }
            
            for key, value in configs.items():
                config = SiteConfig.query.filter_by(config_key=key).first()
                if config:
                    config.config_value = value
                else:
                    config = SiteConfig(config_key=key, config_value=value)
                    db.session.add(config)
            
            db.session.commit()
            flash('Configuración visual actualizada exitosamente', 'success')
            return redirect(url_for('admin_customization'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar la configuración: {str(e)}', 'error')
    
    configs = {}
    for key in ['primary_color', 'secondary_color', 'light_color', 'bg_color']:
        config = SiteConfig.query.filter_by(config_key=key).first()
        configs[key] = config.config_value if config else ''
    
    return render_template('admin_customization.html', configs=configs)

@app.route('/admin/payments', methods=['GET', 'POST'])
@login_required
def admin_payments():
    if request.method == 'POST':
        try:
            action = request.form.get('action')
            
            if action == 'toggle':
                payment_id = int(request.form.get('payment_id'))
                payment = PaymentMethod.query.get_or_404(payment_id)
                payment.enabled = not payment.enabled
                db.session.commit()
                flash(f'Método de pago {payment.name} {"activado" if payment.enabled else "desactivado"}', 'success')
            
            elif action == 'update_order':
                for key, value in request.form.items():
                    if key.startswith('order_'):
                        payment_id = int(key.split('_')[1])
                        payment = PaymentMethod.query.get(payment_id)
                        if payment:
                            payment.display_order = int(value)
                db.session.commit()
                flash('Orden de visualización actualizado', 'success')
            
            return redirect(url_for('admin_payments'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'error')
    
    payments = PaymentMethod.query.order_by(PaymentMethod.display_order).all()
    return render_template('admin_payments.html', payments=payments)

@app.route('/admin/change-password', methods=['GET', 'POST'])
@login_required
def admin_change_password():
    if request.method == 'POST':
        try:
            current_password = request.form.get('current_password', '')
            new_password = request.form.get('new_password', '')
            confirm_password = request.form.get('confirm_password', '')
            
            admin = AdminUser.query.get(session['admin_id'])
            
            if not admin:
                flash('Error: Usuario administrador no encontrado', 'error')
                return redirect(url_for('admin_dashboard'))
            
            if not check_password_hash(admin.password, current_password):
                flash('Contraseña actual incorrecta', 'error')
                return render_template('admin_change_password.html')
            
            if new_password != confirm_password:
                flash('Las contraseñas nuevas no coinciden', 'error')
                return render_template('admin_change_password.html')
            
            if len(new_password) < 6:
                flash('La contraseña debe tener al menos 6 caracteres', 'error')
                return render_template('admin_change_password.html')
            
            admin.password = generate_password_hash(new_password)
            db.session.commit()
            flash('Contraseña actualizada exitosamente', 'success')
            return redirect(url_for('admin_dashboard'))
            
        except Exception as e:
            db.session.rollback()
            flash(f'Error al cambiar la contraseña: {str(e)}', 'error')
    
    return render_template('admin_change_password.html')

@app.route('/admin/paypal-config', methods=['GET', 'POST'])
@login_required
def admin_paypal_config():
    config = PayPalConfig.query.first()
    if not config:
        config = PayPalConfig()
        db.session.add(config)
        db.session.commit()
    
    if request.method == 'POST':
        try:
            config.client_id = request.form.get('client_id', '').strip()
            config.client_secret = request.form.get('client_secret', '').strip()
            config.mode = request.form.get('mode', 'sandbox')
            config.webhook_url = request.form.get('webhook_url', '').strip()
            config.enabled = request.form.get('enabled') == 'on'
            
            db.session.commit()
            flash('Configuración de PayPal actualizada exitosamente', 'success')
            return redirect(url_for('admin_paypal_config'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar configuración: {str(e)}', 'error')
    
    return render_template('admin_paypal_config.html', config=config)

@app.route('/admin/banco-pichincha-config', methods=['GET', 'POST'])
@login_required
def admin_banco_pichincha_config():
    config = BancoPichincha.query.first()
    if not config:
        config = BancoPichincha()
        db.session.add(config)
        db.session.commit()
    
    if request.method == 'POST':
        try:
            config.api_type = request.form.get('api_type', 'REST')
            config.api_url = request.form.get('api_url', '').strip()
            config.merchant_id = request.form.get('merchant_id', '').strip()
            config.api_key = request.form.get('api_key', '').strip()
            config.api_secret = request.form.get('api_secret', '').strip()
            config.callback_url = request.form.get('callback_url', '').strip()
            config.enabled = request.form.get('enabled') == 'on'
            
            db.session.commit()
            flash('Configuración de Banco Pichincha actualizada exitosamente', 'success')
            return redirect(url_for('admin_banco_pichincha_config'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar configuración: {str(e)}', 'error')
    
    return render_template('admin_banco_pichincha_config.html', config=config)

def init_defaults():
    with app.app_context():
        admin = AdminUser.query.filter_by(username='admin').first()
        if not admin:
            admin = AdminUser()
            admin.username = 'admin'
            admin.password = generate_password_hash('admin123')
            db.session.add(admin)
            db.session.commit()
            print("Admin user created successfully: username='admin', password='admin123'")
        
        if PaymentMethod.query.count() == 0:
            payment_methods = [
                PaymentMethod(name='PayPal', enabled=True, display_order=1),
                PaymentMethod(name='Banco Pichincha (Botón de Pago)', enabled=True, display_order=2),
                PaymentMethod(name='Contacto Personal', enabled=True, display_order=3)
            ]
            for pm in payment_methods:
                db.session.add(pm)
            db.session.commit()
            print("Payment methods initialized")
        
        if PayPalConfig.query.count() == 0:
            paypal = PayPalConfig(
                mode='sandbox',
                webhook_url='https://greenmarketecuador4.onrender.com/paypal/webhook'
            )
            db.session.add(paypal)
            db.session.commit()
            print("PayPal configuration initialized")
        
        if BancoPichincha.query.count() == 0:
            banco = BancoPichincha(
                api_type='REST',
                callback_url='https://greenmarketecuador4.onrender.com/banco-pichincha/callback'
            )
            db.session.add(banco)
            db.session.commit()
            print("Banco Pichincha configuration initialized")

with app.app_context():
    db.create_all()
    init_defaults()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "False") == "True")

