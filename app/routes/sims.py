"""Virtual number routes: buy a number, view orders, and OTP history."""
from flask import Blueprint, render_template, session, redirect, url_for, request
from app.services.sim_provider import SIMProviderService
from app.services.db_service import DBService

sims_bp = Blueprint('sims', __name__, url_prefix='/sims')


@sims_bp.before_request
def require_user():
    """Ensure user is logged in before accessing SIM services."""
    if not session.get('user'):
        return redirect(url_for('auth.login', next=request.path))


def _require_user():
    return session.get('user')


@sims_bp.route('/us-canada', endpoint='us_canada')
@sims_bp.route('/order-us-canada', endpoint='order_us_canada')
def us_canada():
    """Order US & Canada Virtual Numbers  -  high-reliability cellular lines."""
    user = _require_user()
    if not user:
        return redirect(url_for('auth.login'))

    config = SIMProviderService.get_us_canada_config()
    wallet = DBService.get_wallet(user['id'])

    why = [
        {'icon': 'shield', 'title': 'Real Cellular SIMs', 'text': 'Direct AT&T, Verizon, T-Mobile & Rogers lines.'},
        {'icon': 'check', 'title': 'WhatsApp Guaranteed', 'text': '100% pre-checked unbanned phone numbers.'},
        {'icon': 'bolt', 'title': 'Instant SMS Delivery', 'text': 'High-priority direct cellular routing.'},
        {'icon': 'refresh', 'title': 'Auto-Refund Protection', 'text': 'Full wallet refund if no SMS is received.'},
    ]

    return render_template(
        'sims/us_canada.html',
        config=config,
        wallet=wallet,
        why=why,
        user=user
    )


@sims_bp.route('/store', endpoint='store')
@sims_bp.route('/buy', endpoint='buy')
@sims_bp.route('/order-numbers', endpoint='order_numbers')
def store():
    """Order Numbers  -  worldwide country + service selection."""
    user = _require_user()
    if not user:
        return redirect(url_for('auth.login'))

    catalog = SIMProviderService.get_catalog()
    wallet = DBService.get_wallet(user['id'])

    why = [
        {'icon': 'bolt', 'title': 'Instant Activation', 'text': 'Numbers ready immediately.'},
        {'icon': 'trend', 'title': 'High Success Rate', 'text': '99% SMS delivery rate.'},
        {'icon': 'globe', 'title': 'Global Coverage', 'text': 'Numbers from 150+ countries.'},
        {'icon': 'shield', 'title': 'Secure Payments', 'text': 'Encrypted transactions.'},
    ]

    return render_template('sims/buy.html', catalog=catalog, wallet=wallet, why=why, user=user)


@sims_bp.route('/my-sims')
def my_sims():
    """My Orders  -  track and manage virtual number orders."""
    import datetime
    from app.services.settings_service import SettingsService
    from app.services.supabase_client import get_supabase_admin
    user = _require_user()
    if not user:
        return redirect(url_for('auth.login'))

    orders = DBService.get_orders(user['id'])
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    # Check which orders have previously received an SMS message in history
    orders_with_sms = set()
    admin = get_supabase_admin()
    if admin and orders and user['id'] != 'demo-user-id':
        order_ids = [str(o['id']) for o in orders if o.get('id')]
        if order_ids:
            try:
                sms_res = admin.table('sim_sms_messages').select('order_id').in_('order_id', order_ids).execute()
                if sms_res.data:
                    orders_with_sms = {str(row['order_id']) for row in sms_res.data}
            except Exception as e:
                print(f"[my_sims] error querying sim_sms_messages: {e}")

    for o in orders:
        status = str(o.get('status', '')).lower()
        has_code = bool(o.get('sms_code'))
        is_active = status in ('active', 'pending') and not has_code
        o['is_active_sim'] = is_active

        # An order has received an OTP if it currently has sms_code, received status, or an archived SMS entry
        has_received_otp = has_code or (str(o.get('id')) in orders_with_sms) or status in ('received', 'completed')
        o['has_received_otp'] = has_received_otp

        try:
            o['price'] = float(o.get('price') or o.get('user_cost') or 0.00)
        except (ValueError, TypeError):
            o['price'] = 0.00

        if 'price_ngn' not in o:
            from app.services.currency_service import reconcile_ngn_amount
            try:
                rate_val = SettingsService.get_usd_ngn_rate()
            except Exception:
                rate_val = 1600.0
            o['price_ngn'] = reconcile_ngn_amount(o['price'], rate_val)
            o['price_formatted'] = f"₦{o['price_ngn']:,.2f}"

        is_react = (o.get('order_type') == 'reactivation') or ('reactivat' in str(o.get('full_sms_text', '')).lower()) or ('reactivat' in str(o.get('notes', '')).lower())
        o['is_react'] = is_react

        remaining = 300
        elapsed = 0
        if is_react and o.get('expires_at'):
            # Only reactivation orders use TextVerified's dynamic carrier window (e.g. 20m, 60m, 120m)
            try:
                exp_str = str(o['expires_at']).replace('Z', '+00:00')
                try:
                    exp_dt = datetime.datetime.fromisoformat(exp_str)
                except ValueError:
                    exp_dt = datetime.datetime.strptime(exp_str, '%Y-%m-%d %H:%M:%S')
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=datetime.timezone.utc)
                remaining = max(0, int((exp_dt - now_utc).total_seconds()))

                if o.get('created_at'):
                    cat_str = str(o['created_at']).replace('Z', '+00:00')
                    try:
                        c_dt = datetime.datetime.fromisoformat(cat_str)
                    except ValueError:
                        c_dt = datetime.datetime.strptime(cat_str, '%Y-%m-%d %H:%M:%S')
                    if c_dt.tzinfo is None:
                        c_dt = c_dt.replace(tzinfo=datetime.timezone.utc)
                    elapsed = max(0, int((now_utc - c_dt).total_seconds()))
            except Exception as e:
                print(f"[my_sims] error calculating expires_at countdown: {e}")
                remaining = 0
                elapsed = 300
        elif o.get('created_at'):
            # Normal number purchases: strictly 5 minutes (300 seconds) wait time!
            try:
                cat_str = str(o['created_at']).replace('Z', '+00:00')
                try:
                    c_dt = datetime.datetime.fromisoformat(cat_str)
                except ValueError:
                    c_dt = datetime.datetime.strptime(cat_str, '%Y-%m-%d %H:%M:%S')
                if c_dt.tzinfo is None:
                    c_dt = c_dt.replace(tzinfo=datetime.timezone.utc)
                elapsed = max(0, int((now_utc - c_dt).total_seconds()))
                remaining = max(0, int(300 - elapsed))
            except Exception:
                remaining = 0
                elapsed = 300

        o['countdown_seconds'] = remaining
        o['elapsed_seconds'] = elapsed
        # Reactivation rule: Reactivations CANNOT be cancelled manually. User must wait until time exhausts or OTP arrives.
        o['can_cancel'] = (not is_react) and (elapsed >= 120)

        # Reactivation availability: Reactivation button remains available for reliable numbers that have received an OTP and are not currently active
        o['reactivation_closed'] = False
        o['can_reactivate'] = has_received_otp and (not is_active)

        # If active order exceeded time window, safely cancel with carrier first before refunding
        if is_active and remaining <= 0:
            try:
                timeout_reason = "Auto-refunded: Reactivation timeout" if is_react else "Auto-refunded: SMS timeout"
                res_ref = SIMProviderService.safe_cancel_and_refund(
                    order=o,
                    user_id=user['id'],
                    reason=timeout_reason,
                    is_react=is_react
                )
                if res_ref.get('already_received'):
                    o['status'] = 'received'
                    o['sms_code'] = res_ref.get('sms_code')
                    o['full_sms_text'] = res_ref.get('full_sms')
                    o['has_received_otp'] = True
                    o['is_active_sim'] = False
                elif res_ref.get('success'):
                    from flask import flash
                    if is_react:
                        o['status'] = 'received'
                    else:
                        o['status'] = 'refunded'
                    o['is_active_sim'] = False
                    flash(
                        f"No code was received for order #{o.get('order_reference', '')} and your wallet was refunded. Please try another carrier or contact the Admin for further assistance.",
                        'warning'
                    )
            except Exception as e:
                print(f"[my_sims] Auto-refund on page load error: {e}")

    # Fetch and merge user rentals so dedicated numbers show seamlessly in order list
    rentals_list = DBService.get_rentals(user['id'])
    for r in rentals_list:
        status = str(r.get('status', 'active')).lower()
        exp = r.get('expires_at')
        rem = 0
        if exp:
            try:
                exp_str = str(exp).replace('Z', '+00:00')
                try:
                    exp_dt = datetime.datetime.fromisoformat(exp_str)
                except ValueError:
                    exp_dt = datetime.datetime.strptime(exp_str, '%Y-%m-%d %H:%M:%S')
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=datetime.timezone.utc)
                rem = max(0, int((exp_dt - now_utc).total_seconds()))
            except Exception:
                rem = 0
        is_active_rent = (status == 'active' and rem > 0)
        try:
            rent_price = float(r.get('user_cost') or r.get('price') or 0.0)
        except (ValueError, TypeError):
            rent_price = 0.0

        rental_order = {
            'id': r.get('id') or r.get('rental_reference'),
            'order_reference': r.get('rental_reference') or f"RNT-{str(r.get('id', ''))[:8].upper()}",
            'service_name': r.get('service_name', 'Dedicated Number'),
            'service_code': r.get('service_code') or 'allservices',
            'phone_number': r.get('phone_number', ''),
            'country_code': r.get('country_code', 'US'),
            'price': rent_price,
            'user_cost': rent_price,
            'status': 'active' if is_active_rent else 'expired',
            'is_rental': True,
            'is_active': is_active_rent,
            'is_active_sim': False,
            'has_received_otp': int(r.get('sms_count') or 0) > 0,
            'duration_days': r.get('duration_days', 3),
            'remaining_seconds': rem,
            'sms_count': int(r.get('sms_count') or 0),
            'last_sms_code': r.get('last_sms_code'),
            'last_sms_text': r.get('last_sms_text'),
            'created_at': r.get('created_at') or r.get('starts_at'),
            'expires_at': exp,
            'order_type': 'rental'
        }
        orders.append(rental_order)

    # Sort unified orders (activations & rentals) by created_at descending
    def _parse_order_date(item):
        val = item.get('created_at')
        if not val:
            return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
        try:
            s = str(val).replace('Z', '+00:00')
            dt = datetime.datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt
        except Exception:
            return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)

    orders.sort(key=_parse_order_date, reverse=True)

    react_fee = SettingsService.get_reactivation_fee()
    rental_catalog = SIMProviderService.get_rental_catalog()
    return render_template('sims/orders.html', orders=orders, user=user, reactivation_fee_usd=react_fee, rental_catalog=rental_catalog)


@sims_bp.route('/rentals', endpoint='rentals')
@sims_bp.route('/rent-number', endpoint='rent_number')
@sims_bp.route('/rent', endpoint='rent')
def rentals():
    """Rent a Number - dedicated long-term virtual numbers (3, 7, 14, 30 days)."""
    user = _require_user()
    if not user:
        return redirect(url_for('auth.login'))

    catalog = SIMProviderService.get_rental_catalog()
    rentals_list = DBService.get_rentals(user['id'])
    wallet = DBService.get_wallet(user['id'])

    import datetime
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    for r in rentals_list:
        status = str(r.get('status', 'active')).lower()
        exp = r.get('expires_at')
        rem = 0
        if exp:
            try:
                exp_str = str(exp).replace('Z', '+00:00')
                try:
                    exp_dt = datetime.datetime.fromisoformat(exp_str)
                except ValueError:
                    exp_dt = datetime.datetime.strptime(exp_str, '%Y-%m-%d %H:%M:%S')
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=datetime.timezone.utc)
                rem = max(0, int((exp_dt - now_utc).total_seconds()))
            except Exception:
                rem = 0
        r['remaining_seconds'] = rem
        r['is_active'] = (status == 'active' and rem > 0)
        if rem <= 0 and status == 'active':
            r['status'] = 'expired'
            r['is_active'] = False

    why = [
        {'icon': 'shield', 'title': '100% Dedicated Line', 'text': 'Guaranteed ownership of the phone number for the entire rental window.'},
        {'icon': 'refresh', 'title': 'Unlimited OTP Codes', 'text': 'Receive multiple SMS verification codes anytime without paying per SMS.'},
        {'icon': 'globe', 'title': 'All-in-One Route', 'text': 'Universal Number option supports all 2,000+ services on the same line.'},
        {'icon': 'clock', 'title': 'Flexible Periods', 'text': 'Choose 3, 7, 14, or 30 days based on your project requirements.'},
    ]

    return render_template(
        'sims/rentals.html',
        catalog=catalog,
        rentals=rentals_list,
        wallet=wallet,
        why=why,
        user=user
    )


@sims_bp.route('/otp-history')
def otp_history():
    """OTP History  -  every verification code received across numbers."""
    user = _require_user()
    if not user:
        return redirect(url_for('auth.login'))

    # Build an OTP feed from orders that have received codes.
    history = DBService.get_orders(user['id'])
    services = sorted(list({h.get('service_name') for h in history if h.get('service_name')}))
    return render_template('sims/otp_history.html', history=history, services=services, user=user)


@sims_bp.route('/esim', endpoint='esim')
@sims_bp.route('/esims', endpoint='esims')
@sims_bp.route('/buy-esim', endpoint='buy_esim')
def esim():
    """Travel & Global Data eSIM Marketplace (Admin-Only)."""
    from app.services.esim_service import EsimService
    user = _require_user()
    if not user:
        return redirect(url_for('auth.login'))

    if user.get('role') != 'admin':
        return redirect(url_for('dashboard.index'))

    esim_cfg = EsimService.get_esim_settings()
    catalog = EsimService.get_storefront_catalog()
    esims_list = EsimService.get_user_esims(user['id'])
    wallet = DBService.get_wallet(user['id'])

    why = [
        {'icon': 'globe', 'title': '160+ Countries Covered', 'text': 'Local, regional, and global 4G/5G data plans with zero roaming surprises.'},
        {'icon': 'bolt', 'title': 'Instant QR Activation', 'text': 'Scan your eSIM QR code or copy the SM-DP+ code and connect in under 60 seconds.'},
        {'icon': 'smartphone', 'title': 'Keep Your WhatsApp & SIM', 'text': 'Use your physical SIM for calls/SMS while routing high-speed data through your eSIM.'},
        {'icon': 'refresh', 'title': 'Hotspot & Top-Up Ready', 'text': 'Full mobile hotspot tethering supported with instant data package top-ups.'},
    ]

    return render_template(
        'sims/esim.html',
        catalog=catalog,
        esims=esims_list,
        wallet=wallet,
        why=why,
        user=user,
        esim_enabled=esim_cfg.get('esim_enabled', True)
    )


