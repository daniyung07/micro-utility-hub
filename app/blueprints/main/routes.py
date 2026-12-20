"""Main dashboard and static page routes."""

from flask import Blueprint, Response, render_template

from app.models import Post

main = Blueprint('main', __name__)

FAVICON_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
    "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
    "<stop offset='0' stop-color='#2563eb'/><stop offset='1' stop-color='#10b981'/>"
    "</linearGradient></defs>"
    "<rect width='64' height='64' rx='16' fill='url(#g)'/>"
    "<path d='M36 10L16 36h14l-2 18 20-26H34l2-18z' fill='#fff'/>"
    "</svg>"
)


@main.route('/')
@main.route('/home')
def home():
    """Render the dashboard homepage with the most recent posts."""
    posts = Post.query.order_by(Post.date_posted.desc()).limit(5).all()
    return render_template('home.html', title='Dashboard', posts=posts, active_page='home')


@main.route('/about')
def about():
    """Render the About page."""
    return render_template('about.html', title='About This Project', active_page='about')


@main.route('/favicon.ico')
def favicon():
    """Serve an SVG favicon so direct /favicon.ico requests never return 404."""
    return Response(FAVICON_SVG, mimetype='image/svg+xml')