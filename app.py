from flask import Flask, render_template, jsonify

app = Flask(__name__)

vault_data = {
    "balance": 0.0,
    "status": "Awaiting Deposit",
    "order_id": "CV-2026-001"
}

@app.route('/')
def home():
    return render_template('index.html', data=vault_data)

@app.route('/deposit', methods=['POST'])
def deposit():
    vault_data["balance"] = 1500.00
    vault_data["status"] = "Locked in Vault"
    return jsonify(vault_data)

@app.route('/release', methods=['POST'])
def release():
    vault_data["balance"] = 0.0
    vault_data["status"] = "Payment Released"
    return jsonify(vault_data)

if __name__ == '__main__':
    app.run(debug=True)