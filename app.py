import sqlite3
import secrets
from flask import Flask, render_template, request, jsonify, session, redirect, url_for

app = Flask(__name__)
app.secret_key = secrets.token_hex(16) # Required for secure sessions
DATABASE = "clearvault.db"

# 1. Setup the Database
def init_db():
    with sqlite3.connect(DATABASE) as conn:
        # Users table
        conn.execute('''CREATE TABLE IF NOT EXISTS users 
            (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, password TEXT, role TEXT)''')
        
        # Vaults table: Now links a Vendor to a specific Customer
        conn.execute('''CREATE TABLE IF NOT EXISTS vaults 
            (id INTEGER PRIMARY KEY AUTOINCREMENT, 
             status TEXT, balance REAL, requested_amount REAL, 
             vendor_id INTEGER, customer_id INTEGER)''')
        
        conn.execute('''CREATE TABLE IF NOT EXISTS logs 
            (id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT, time TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        conn.commit()

init_db()

# Helper function to find users
def get_user(username):
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, username, password, role FROM users WHERE username=?", (username,))
        return cursor.fetchone()

# 2. Authentication Routes
@app.route('/signup', methods=['POST'])
def signup():
    data = request.json
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO users (username, password, role) VALUES (?, ?, ?)", 
                       (data['username'], data['password'], data['role']))
        conn.commit()
    return jsonify({"message": "User created successfully"})

@app.route('/login', methods=['POST'])
def login():
    data = request.json
    user = get_user(data['username'])
    if user and user[2] == data['password']:
        session['user_id'] = user[0]
        session['username'] = user[1]
        session['role'] = user[3]
        return jsonify({"message": "Login successful", "role": user[3]})
    return jsonify({"error": "Invalid credentials"}), 401

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('home'))

# 3. Main Application Routes
@app.route('/')
def home():
    if 'username' not in session:
        return render_template('login.html')
    
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT status, balance, requested_amount FROM vaults WHERE id=1")
        row = cursor.fetchone()
        
        # SAFETY CHECK: If the table is empty, create a default row
        if row is None:
            cursor.execute("INSERT INTO vaults (status, balance, requested_amount) VALUES (?, ?, ?)", 
                           ('Awaiting Request', 0.0, 0.0))
            conn.commit()
            # Fetch it again now that it exists
            cursor.execute("SELECT status, balance, requested_amount FROM vaults WHERE id=1")
            row = cursor.fetchone()

        data = {
            "status": row[0], 
            "balance": row[1], 
            "requested": row[2],
            "role": session['role'],
            "user": session['username']
        }
    return render_template('index.html', data=data)

@app.route('/request_payment', methods=['POST'])
def request_payment():
    data = request.json
    amount_str = data.get('amount')
    customer_name = data.get('customer_name', '').strip()
    
    # 1. Basic Field Validation
    if not amount_str or not customer_name:
        return jsonify({"error": "Both amount and customer username are required."}), 400
        
    try:
        amount = float(amount_str)
        if amount <= 0:
            return jsonify({"error": "Request amount must be greater than zero."}), 400
    except ValueError:
        return jsonify({"error": "Invalid amount format."}), 400
    
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        
        # 2. Username Validation
        cursor.execute("SELECT id, role FROM users WHERE username=?", (customer_name,))
        customer = cursor.fetchone()
        
        if not customer:
            return jsonify({"error": f"User '{customer_name}' does not exist."}), 404
        
        if customer[1] != 'customer':
            return jsonify({"error": "You can only request payment from a 'Customer' account."}), 400
            
        # Update vault for this specific pair
        cursor.execute("""UPDATE vaults SET requested_amount=?, status='Awaiting Customer Acceptance', 
                          vendor_id=?, customer_id=? WHERE id=1""", 
                       (amount, session['user_id'], customer[0]))
        
        cursor.execute("INSERT INTO logs (message) VALUES (?)", 
                       (f"Vendor {session['username']} requested R{amount:,.2f} from {customer_name}",))
        conn.commit()
    return jsonify({"status": "Awaiting Acceptance"})

@app.route('/accept_request', methods=['POST'])
def accept_request():
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE vaults SET status='Request Accepted - Awaiting Deposit' WHERE id=1")
        cursor.execute("INSERT INTO logs (message) VALUES (?)", ("Customer accepted the payment request.",))
        conn.commit()
    return jsonify({"status": "Accepted"})

@app.route('/deposit', methods=['POST'])
def deposit():
    payment_amount = float(request.json.get('amount'))
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT requested_amount FROM vaults WHERE id=1")
        requested = cursor.fetchone()[0]
        
        # Enforce "Higher Amount" rule
        if payment_amount < requested:
            return jsonify({"error": f"Amount must be at least R{requested:,.2f}"}), 400
            
        cursor.execute("UPDATE vaults SET status='Locked in Vault', balance=? WHERE id=1", (payment_amount,))
        cursor.execute("INSERT INTO logs (message) VALUES (?)", (f'Customer deposited R{payment_amount:,.2f}.',))
        conn.commit()
    return jsonify({"status": "Locked in Vault", "balance": payment_amount})

@app.route('/release', methods=['POST'])
def release():
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE vaults SET status='Payment Released', balance=0.0 WHERE id=1")
        cursor.execute("INSERT INTO logs (message) VALUES (?)", ('Service confirmed. Funds RELEASED to Vendor.',))
        conn.commit()
    return jsonify({"status": "Payment Released", "balance": 0.0})

@app.route('/refund', methods=['POST'])
def refund():
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT status FROM vaults WHERE id=1")
        current_status = cursor.fetchone()[0]
        
        if current_status == 'Locked in Vault':
            cursor.execute("UPDATE vaults SET status='Refunded', balance=0.0 WHERE id=1")
            cursor.execute("INSERT INTO logs (message) VALUES (?)", ('Funds REFUNDED to customer.',))
            conn.commit()
            return jsonify({"status": "Refunded", "balance": 0.0})
        return jsonify({"error": "Invalid state"}), 400

@app.route('/get_logs', methods=['GET'])
def get_logs():
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT message, time FROM logs ORDER BY id DESC LIMIT 10")
        logs = [{"message": row[0], "time": row[1]} for row in cursor.fetchall()]
    return jsonify(logs)

# 4. START SERVER (Final step)
if __name__ == '__main__':
    app.run(debug=True)