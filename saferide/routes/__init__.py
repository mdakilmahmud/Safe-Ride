def register_blueprints(app):
    from .account import bp as account_bp
    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .main import bp as main_bp
    from .trips import bp as trips_bp

    for bp in (main_bp, auth_bp, account_bp, trips_bp, admin_bp):
        app.register_blueprint(bp)
