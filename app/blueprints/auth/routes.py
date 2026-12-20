"""Authentication, password reset, and user profile routes."""

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError

from app import db
from app.forms import (
    EditProfileForm,
    LoginForm,
    RegistrationForm,
    RequestResetForm,
    ResetPasswordForm,
)
from app.models import User
from app.utils import delete_picture, is_safe_url, save_base64_picture

auth = Blueprint('auth', __name__)


def send_reset_email(user: User) -> None:
    """Generate a reset token and log the URL (simulated email delivery)."""
    token = user.get_reset_token()
    reset_url = url_for('auth.reset_token', token=token, _external=True)
    current_app.logger.info(
        'Password reset link generated (simulated email) for %s: %s',
        user.email,
        reset_url,
    )


@auth.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))

    form = RegistrationForm()
    if form.validate_on_submit():
        user = User(
            username=form.username.data.strip().lower(),
            email=form.email.data.strip().lower(),
        )
        user.set_password(form.password.data)
        try:
            db.session.add(user)
            db.session.commit()
            flash('Your account has been created! You are now able to log in.', 'success')
            return redirect(url_for('auth.login'))
        except IntegrityError:
            db.session.rollback()
            flash('Registration failed. Username or email already exists.', 'error')
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Unexpected error during registration')
            flash('An unexpected error occurred during registration.', 'error')

    return render_template('register.html', title='Register', form=form, active_page='register')


@auth.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))

    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(form.password.data):
            login_user(user)
            flash(f'Welcome back, {user.username}!', 'success')
            next_page = request.args.get('next')
            if is_safe_url(next_page):
                return redirect(next_page)
            return redirect(url_for('main.home'))
        flash('Login unsuccessful. Please check email and password.', 'error')

    return render_template('login.html', title='Login', form=form, active_page='login')


@auth.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('main.home'))


@auth.route('/reset_password', methods=['GET', 'POST'])
def reset_request():
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))

    form = RequestResetForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data.strip().lower()).first()
        if user:
            send_reset_email(user)
        flash('If an account exists for that email, instructions have been sent.', 'info')
        return redirect(url_for('auth.login'))

    return render_template('reset_request.html', title='Request Reset', form=form)


@auth.route('/reset_password/<token>', methods=['GET', 'POST'])
def reset_token(token):
    if current_user.is_authenticated:
        return redirect(url_for('main.home'))

    user = User.verify_reset_token(token)
    if not user:
        flash('That is an invalid or expired token.', 'error')
        return redirect(url_for('auth.login'))

    form = ResetPasswordForm()
    if form.validate_on_submit():
        user.set_password(form.password.data)
        db.session.commit()
        flash('Your password has been reset. You can now log in.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('reset_token.html', title='Reset Password', form=form)


@auth.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    form = EditProfileForm(obj=current_user)

    if form.validate_on_submit():
        new_username = form.username.data.strip().lower()
        new_email = form.email.data.strip().lower()

        if new_email != current_user.email and User.query.filter_by(email=new_email).first():
            flash('Email already taken by another user. Update failed.', 'error')
            return redirect(url_for('auth.profile'))

        if new_username != current_user.username and User.query.filter_by(username=new_username).first():
            flash('Username already taken by another user. Update failed.', 'error')
            return redirect(url_for('auth.profile'))

        old_picture = current_user.image_file
        new_image_file = None
        cropped_data = (form.image_data_uri.data or '').strip()

        if cropped_data:
            try:
                new_image_file = save_base64_picture(cropped_data)
            except ValueError as exc:
                flash(str(exc), 'error')
                return redirect(url_for('auth.profile'))

        current_user.username = new_username
        current_user.email = new_email
        current_user.country = form.country.data.strip()
        current_user.state = form.state.data.strip()
        if new_image_file:
            current_user.image_file = new_image_file

        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if new_image_file:
                delete_picture(new_image_file)
            flash('An unexpected error occurred during profile update.', 'error')
            return redirect(url_for('auth.profile'))

        if new_image_file and old_picture != new_image_file:
            delete_picture(old_picture)

        flash('Your profile has been updated successfully.', 'success')
        return redirect(url_for('auth.user_profile', username=current_user.username))

    return render_template('profile.html', title='Account Settings', form=form, active_page='profile')


@auth.route('/profile/<username>', methods=['GET'])
def user_profile(username):
    user = User.query.filter_by(username=username.strip().lower()).first()
    if user is None:
        abort(404)

    return render_template(
        'public_profile.html',
        profile_user=user,
        title=f"{user.username}'s Profile",
        active_page='profile',
    )