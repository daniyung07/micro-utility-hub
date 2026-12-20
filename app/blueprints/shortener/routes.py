"""URL shortener routes."""

from flask import Blueprint, current_app, flash, redirect, render_template, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from app import db
from app.forms import ShortenerForm
from app.models import ShortLink
from app.utils import generate_short_code, is_safe_http_url

short = Blueprint('shortener', __name__)


def _generate_unique_code(max_attempts: int = 5) -> str | None:
    for _ in range(max_attempts):
        code = generate_short_code()
        if not ShortLink.query.filter_by(short_url=code).first():
            return code
    return None


@short.route('/create', methods=['GET', 'POST'])
@login_required
def create():
    """Display the URL shortener form and create a unique short link per user."""
    form = ShortenerForm()
    if form.validate_on_submit():
        original_url = form.original_url.data.strip()

        existing_link = ShortLink.query.filter_by(
            user_id=current_user.id,
            url=original_url,
        ).first()
        if existing_link:
            flash(f'This URL has already been shortened! Code: /links/{existing_link.short_url}', 'info')
            return redirect(url_for('shortener.index'))

        short_code = _generate_unique_code()
        if not short_code:
            flash('Error: Could not generate a unique short code. Please try again.', 'error')
            return redirect(url_for('shortener.create'))

        new_link = ShortLink(
            url=original_url,
            short_url=short_code,
            link_creator=current_user,
        )
        try:
            db.session.add(new_link)
            db.session.commit()
            flash(f'Success! Your short link is ready: /links/{short_code}', 'success')
            return redirect(url_for('shortener.index'))
        except IntegrityError:
            db.session.rollback()
            flash('An error occurred. Please try again.', 'error')
            return redirect(url_for('shortener.create'))
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Failed to save short link')
            flash('An internal error occurred while saving the link. Please try again.', 'error')

    return render_template(
        'shortener_create.html',
        title='Shorten URL',
        form=form,
        active_page='shortener',
    )


@short.route('/')
@login_required
def index():
    """Display all short links created by the current user."""
    user_links = (
        ShortLink.query.filter_by(user_id=current_user.id)
        .order_by(ShortLink.id.desc())
        .all()
    )
    return render_template(
        'shortener_index.html',
        title='Manage Links',
        links=user_links,
        active_page='shortener',
    )


@short.route('/<string:code>')
def redirect_to_url(code):
    """Increment click count atomically and redirect to the original URL."""
    link = ShortLink.query.filter_by(short_url=code).first()
    if not link or not is_safe_http_url(link.url):
        flash(f'Error: The short link "{code}" does not exist.', 'error')
        return redirect(url_for('main.home'))

    ShortLink.query.filter_by(id=link.id).update({ShortLink.clicks: ShortLink.clicks + 1})
    db.session.commit()
    return redirect(link.url)


@short.route('/<int:link_id>/delete', methods=['POST'])
@login_required
def delete_link(link_id):
    """Delete a user-owned short link."""
    link = db.get_or_404(ShortLink, link_id)
    if link.user_id != current_user.id:
        flash('Error: You are not authorized to delete this link.', 'error')
        return redirect(url_for('shortener.index'))

    short_code = link.short_url
    db.session.delete(link)
    db.session.commit()
    flash(f'Short link /links/{short_code} has been permanently deleted.', 'success')
    return redirect(url_for('shortener.index'))