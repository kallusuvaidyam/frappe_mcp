"""
mailer.py — Gmail SMTP email sender for OTP delivery.
"""

import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from config import get_config


def send_otp_email(otp: str) -> dict:
    """Send OTP to the configured receiver email via Gmail SMTP."""
    cfg = get_config()
    ec = cfg.email_otp

    if not ec.sender_email:
        return {"success": False, "error": "email_otp not configured in config.json"}

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"Frappe MCP OTP: {otp}"
        msg["From"] = ec.sender_email
        msg["To"] = ec.receiver_email

        body = (
            f"Your Frappe MCP verification code:\n\n"
            f"  {otp}\n\n"
            f"Valid for 10 minutes. One-time use only."
        )
        msg.attach(MIMEText(body, "plain"))

        context = ssl.create_default_context()
        with smtplib.SMTP(ec.smtp_host, ec.smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls(context=context)
            server.login(ec.sender_email, ec.sender_password)
            server.sendmail(ec.sender_email, ec.receiver_email, msg.as_string())

        return {"success": True}

    except smtplib.SMTPAuthenticationError:
        return {
            "success": False,
            "error": "Gmail auth failed. Check sender_email and sender_password in config.json → email_otp.",
        }
    except smtplib.SMTPException as e:
        return {"success": False, "error": f"SMTP error: {e}"}
    except Exception as e:
        return {"success": False, "error": f"Email send failed: {e}"}
