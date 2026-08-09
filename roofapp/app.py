from flask import Flask, render_template, request
import smtplib
import os

# Create the Flask app instance
app = Flask(__name__)

# Add other routes and functionality as needed
from werkzeug.middleware.proxy_fix import ProxyFix

app.wsgi_app = ProxyFix(
    app.wsgi_app,
    x_for=1,
    x_proto=1,
    x_host=1,
    x_prefix=1
)


@app.route('/')
def index():
    return render_template('index.html', active_page=request.endpoint)

@app.route('/about')
def about():
    return render_template('about.html', active_page=request.endpoint)

@app.route('/services')
def services():
    return render_template('services.html', active_page=request.endpoint)

@app.route('/contact')
def contact():
    return render_template('contact.html', active_page=request.endpoint)

@app.route('/gallery')
def gallery():
    # List of gallery images (file names)
    gallery_images = [
        'gallery1.jpg',
        'gallery2.jpg',
        'gallery3.jpg',
        'gallery4.jpg',
        'gallery5.jpg',
        'gallery6.jpg',
        'gallery7.jpg'
    ]
    return render_template('gallery.html', active_page=request.endpoint, gallery_images=gallery_images)


# Email sending function
def send_email(name, sender_email, message):
    recipient_email = "boveyroofing@outlook.com"
    subject = "New Contact Form Submission"
    email_body = f"Name: {name}\nEmail: {sender_email}\nMessage:\n{message}"

    # SMTP Configuration (For Outlook)
    smtp_server = "smtp.office365.com"
    smtp_port = 587
    smtp_username = "your_outlook_email@outlook.com"  # Use your Outlook email here
    smtp_password = "your_password"  # Replace with the actual password or use an environment variable

    try:
        server = smtplib.SMTP(smtp_server, smtp_port)
        server.starttls()  # Secure the connection
        server.login(smtp_username, smtp_password)
        email_message = f"Subject: {subject}\n\n{email_body}"
        server.sendmail(smtp_username, recipient_email, email_message)
        server.quit()
        return "Email sent successfully!"
    except Exception as e:
        return f"Error sending email: {e}"

# Route to handle form submission
@app.route("/send-email", methods=["POST"])
def handle_form():
    name = request.form.get("name")
    email = request.form.get("email")
    message = request.form.get("message")

    if name and email and message:
        result = send_email(name, email, message)
        return result
    return "Error: Missing form fields!"


