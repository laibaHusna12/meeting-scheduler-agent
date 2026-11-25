import os
import requests
from flask import Flask, request, jsonify
import session_state

app = Flask(__name__)

@app.route('/login', methods=['POST'])
def login():
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')

    # Check if the username and password are correct
    if username == 'admin' and password == 'password':
        # Set a cookie in the response
        response = jsonify({'message': 'Login successful'})
        response.set_cookie('session', '1234567890', secure=True, httponly=True)
        return response
    else:
        return jsonify({'message': 'Invalid credentials'}), 401

@app.route('/logout', methods=['POST'])
def logout():
    # Remove the cookie from the response
    response = jsonify({'message': 'Logout successful'})
    response.set_cookie('session', '', expires=0)
    return response

@app.route('/refresh', methods=['GET'])
def refresh():
    # Check if the user is logged in
    if 'session' in session_state and 'just_logged_out' not in session_state:
        # Refresh the session
        session_state.just_logged_out = False
        return jsonify({'message': 'Session refreshed'})
    else:
        return jsonify({'message': 'User not logged in'}), 401

if __name__ == '__main__':
    app.run(debug=True)
